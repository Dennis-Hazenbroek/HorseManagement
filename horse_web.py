#!/usr/bin/env python3
import argparse
import csv
import io
import ipaddress
import json
import secrets
import threading
import time
from datetime import date
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import horse_management

WEB_DIR = Path(__file__).resolve().parent / "web"
SESSION_COOKIE = "horse_session"
SESSION_LIFETIME = 8 * 60 * 60
LOGIN_WINDOW = 15 * 60
LOGIN_LIMIT = 5
MAX_REQUEST_SIZE = 64 * 1024
DUMMY_SALT = bytes(16)
DUMMY_HASH = horse_management.hash_password("invalid-account", DUMMY_SALT)
PROFILE_FIELDS = (
    "Name",
    "Clipped",
    "Farrier",
    "Physio",
    "Chiropractor",
    "Vaccinations",
    "Dentist",
    "Wormed",
    "Vet Notes",
)
CSV_FIELDS = (
    "Status",
    *PROFILE_FIELDS,
    "Date of Leaving",
    "Leave Reason",
    "Date of Return",
    "Return Reason",
)
DATE_FIELDS = (
    "Farrier",
    "Physio",
    "Chiropractor",
    "Vaccinations",
    "Dentist",
    "Wormed",
)
PAST_DATE_FIELDS = {"Physio", "Chiropractor", "Dentist", "Wormed"}
SESSIONS = {}
LOGIN_FAILURES = {}
STATE_LOCK = threading.RLock()


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def csv_cell(value):
    text = "" if value is None else str(value)
    if text.startswith("'") or text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return f"'{text}"
    return text


def imported_csv_cell(value):
    if value.startswith("''"):
        return value[1:]
    if value.startswith("'") and value[1:].lstrip(" \t\r\n").startswith(
        ("=", "+", "-", "@")
    ):
        return value[1:]
    return value


class HorseWebHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self'; style-src 'self'; "
            "script-src 'self'; connect-src 'self'; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'",
        )
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/session":
            if not self.require_secure_transport():
                return
            self.send_session()
        elif path == "/api/horses":
            if not self.require_secure_transport():
                return
            self.send_horse_data()
        elif path == "/api/export":
            if not self.require_secure_transport():
                return
            self.send_csv_data()
        else:
            super().do_GET()

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/api/login":
            if not self.require_secure_transport():
                return
            self.login()
        elif path == "/api/logout":
            if not self.require_secure_transport():
                return
            self.logout()
        elif path == "/api/horses":
            if not self.require_secure_transport():
                return
            self.mutate_horse_data()
        elif path == "/api/import":
            if not self.require_secure_transport():
                return
            self.import_csv_data()
        else:
            self.send_json({"error": "Not found."}, HTTPStatus.NOT_FOUND)

    def require_secure_transport(self):
        if self.server.allow_insecure_http:
            return True

        forwarded_proto = self.headers.get("X-Forwarded-Proto", "").split(",")[-1].strip()
        if (
            self.client_address[0] in ("127.0.0.1", "::1")
            and forwarded_proto.casefold() == "https"
        ):
            return True

        self.send_json(
            {"error": "HTTPS is required to sign in or access horse records."},
            HTTPStatus.UPGRADE_REQUIRED,
        )
        return False

    def send_json(self, data, status=HTTPStatus.OK, set_cookie=None):
        response = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(response)))
        if set_cookie:
            self.send_header("Set-Cookie", set_cookie)
        self.end_headers()
        self.wfile.write(response)

    def session_cookie(self, token="", expired=False):
        parts = [
            f"{SESSION_COOKIE}={token}",
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
        ]
        if self.server.secure_cookies:
            parts.append("Secure")
        parts.append("Max-Age=0" if expired else f"Max-Age={SESSION_LIFETIME}")
        return "; ".join(parts)

    def read_json_body(self):
        if self.headers.get_content_type() != "application/json":
            raise ApiError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send JSON data.")

        try:
            content_length = int(self.headers.get("Content-Length", ""))
        except ValueError as error:
            raise ApiError(HTTPStatus.LENGTH_REQUIRED, "A content length is required.") from error

        if content_length < 0:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Invalid content length.")
        if content_length > MAX_REQUEST_SIZE:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request is too large.")

        try:
            body = json.loads(self.rfile.read(content_length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Request body must be valid JSON.") from error
        if not isinstance(body, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Request body must be a JSON object.")
        return body

    def get_session(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None, None

        morsel = cookie.get(SESSION_COOKIE)
        if morsel is None:
            return None, None

        token = morsel.value
        with STATE_LOCK:
            session = SESSIONS.get(token)
            if session and session["expires_at"] <= time.monotonic():
                del SESSIONS[token]
                session = None
        return (token, session) if session else (None, None)

    def send_session(self):
        _, session = self.get_session()
        if session is None:
            self.send_json({"authenticated": False})
            return

        self.send_json({
            "authenticated": True,
            "username": session["username"],
            "role": session["role"],
            "csrf_token": session["csrf_token"],
        })

    def require_session(self):
        token, session = self.get_session()
        if session is None:
            self.send_json(
                {"error": "Please sign in to continue."},
                HTTPStatus.UNAUTHORIZED,
                set_cookie=self.session_cookie(expired=True),
            )
            return None, None
        return token, session

    def verify_csrf(self, session):
        supplied = self.headers.get("X-CSRF-Token", "")
        return secrets.compare_digest(supplied, session["csrf_token"])

    def login_client_key(self):
        forwarded_for = self.headers.get("X-Forwarded-For")
        if forwarded_for and self.client_address[0] in ("127.0.0.1", "::1"):
            candidate = forwarded_for.split(",")[-1].strip()
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
        return self.client_address[0]

    def login(self):
        try:
            body = self.read_json_body()
        except ApiError as error:
            self.send_json({"error": str(error)}, error.status)
            return

        username = body.get("username")
        password = body.get("password")
        if (
            not isinstance(username, str)
            or not isinstance(password, str)
            or not username.strip()
            or len(username) > 128
            or len(password) > 1024
        ):
            self.send_json(
                {"error": "Enter a valid username and password."},
                HTTPStatus.BAD_REQUEST,
            )
            return

        client_key = self.login_client_key()
        now = time.monotonic()
        with STATE_LOCK:
            for key, attempts in list(LOGIN_FAILURES.items()):
                recent_attempts = [
                    attempt for attempt in attempts if now - attempt < LOGIN_WINDOW
                ]
                if recent_attempts:
                    LOGIN_FAILURES[key] = recent_attempts
                else:
                    del LOGIN_FAILURES[key]
            failures = LOGIN_FAILURES.get(client_key, [])
        if len(failures) >= LOGIN_LIMIT:
            self.send_json(
                {"error": "Too many sign-in attempts. Try again in 15 minutes."},
                HTTPStatus.TOO_MANY_REQUESTS,
            )
            return

        try:
            users = horse_management.load_authentication(create_if_missing=False)
        except (OSError, RuntimeError, ValueError) as error:
            self.log_error("Unable to load authentication configuration: %s", error)
            self.send_json(
                {"error": "Authentication is temporarily unavailable."},
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        account = users.get(username.strip().casefold())
        valid_password = False
        try:
            if account is None:
                actual_hash = horse_management.hash_password(password, DUMMY_SALT)
                secrets.compare_digest(actual_hash, DUMMY_HASH)
            else:
                salt = bytes.fromhex(account["salt"])
                expected_hash = bytes.fromhex(account["password_hash"])
                if len(salt) != 16 or len(expected_hash) != 32:
                    raise ValueError("Invalid password hash configuration.")
                actual_hash = horse_management.hash_password(password, salt)
                valid_password = secrets.compare_digest(actual_hash, expected_hash)
        except ValueError as error:
            self.log_error("Invalid password hash configuration: %s", error)
            self.send_json(
                {"error": "Authentication is temporarily unavailable."},
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        if account is None or not valid_password:
            with STATE_LOCK:
                LOGIN_FAILURES.setdefault(client_key, []).append(now)
            self.send_json(
                {"error": "Invalid username or password."},
                HTTPStatus.UNAUTHORIZED,
            )
            return

        token = secrets.token_urlsafe(32)
        session = {
            "username": username.strip(),
            "role": account["role"],
            "csrf_token": secrets.token_urlsafe(32),
            "expires_at": time.monotonic() + SESSION_LIFETIME,
        }
        with STATE_LOCK:
            for old_token, old_session in list(SESSIONS.items()):
                if old_session["expires_at"] <= time.monotonic():
                    del SESSIONS[old_token]
            SESSIONS[token] = session
            LOGIN_FAILURES.pop(client_key, None)

        self.send_json(
            {
                "authenticated": True,
                "username": session["username"],
                "role": session["role"],
                "csrf_token": session["csrf_token"],
            },
            set_cookie=self.session_cookie(token),
        )

    def logout(self):
        token, session = self.require_session()
        if session is None:
            return

        if not self.verify_csrf(session):
            self.send_json({"error": "Invalid security token."}, HTTPStatus.FORBIDDEN)
            return

        with STATE_LOCK:
            SESSIONS.pop(token, None)
        self.send_json(
            {"authenticated": False},
            set_cookie=self.session_cookie(expired=True),
        )

    def send_horse_data(self):
        _, session = self.require_session()
        if session is None:
            return

        try:
            with STATE_LOCK:
                data = horse_management.load_data()
        except (OSError, ValueError) as error:
            self.log_error("Unable to load horse data: %s", error)
            self.send_json(
                {"error": "Unable to load horse records."},
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        self.send_json(data)

    def send_csv_data(self):
        _, session = self.require_session()
        if session is None:
            return

        try:
            with STATE_LOCK:
                data = horse_management.load_data()
            output = io.StringIO(newline="")
            output.write("\ufeff")
            writer = csv.DictWriter(output, fieldnames=CSV_FIELDS, lineterminator="\r\n")
            writer.writeheader()
            for status, key in (
                ("Active", "available_horses"),
                ("Left", "left_horses"),
            ):
                for horse in data[key]:
                    row = {"Status": status}
                    for field in PROFILE_FIELDS:
                        row[field] = horse.get(field, "")
                    row["Date of Leaving"] = (
                        horse.get("Date of Leaving") or horse.get("date_left", "")
                    )
                    row["Leave Reason"] = horse.get("Leave Reason", "")
                    row["Date of Return"] = (
                        horse.get("Date of Return") or horse.get("date_returned", "")
                    )
                    row["Return Reason"] = horse.get("Return Reason", "")
                    writer.writerow({
                        field: csv_cell(row.get(field, ""))
                        for field in CSV_FIELDS
                    })
            response = output.getvalue().encode("utf-8")
        except (OSError, ValueError, csv.Error) as error:
            self.log_error("Unable to export horse data: %s", error)
            self.send_json(
                {"error": "Unable to export horse records."},
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Length", str(len(response)))
        self.send_header(
            "Content-Disposition",
            'attachment; filename="horse_records.csv"',
        )
        self.end_headers()
        self.wfile.write(response)

    def read_csv_body(self):
        if self.headers.get_content_type() != "text/csv":
            raise ApiError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send a CSV file.")

        try:
            content_length = int(self.headers.get("Content-Length", ""))
        except ValueError as error:
            raise ApiError(HTTPStatus.LENGTH_REQUIRED, "A content length is required.") from error

        if content_length < 0:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Invalid content length.")
        if content_length > MAX_REQUEST_SIZE:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "CSV file is too large.")

        try:
            return self.rfile.read(content_length).decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ApiError(HTTPStatus.BAD_REQUEST, "CSV must be encoded as UTF-8.") from error

    def parse_csv_records(self, content):
        reader = csv.DictReader(io.StringIO(content, newline=""), strict=True)
        if not reader.fieldnames:
            raise ApiError(HTTPStatus.BAD_REQUEST, "CSV must include a header row.")

        reader.fieldnames = [field.strip() for field in reader.fieldnames]
        required_fields = {"Status", *PROFILE_FIELDS}
        if (
            len(reader.fieldnames) != len(set(reader.fieldnames))
            or not required_fields.issubset(reader.fieldnames)
            or not set(reader.fieldnames).issubset(CSV_FIELDS)
        ):
            expected = ", ".join(CSV_FIELDS)
            raise ApiError(
                HTTPStatus.BAD_REQUEST,
                f"CSV headers must use the exported horse fields: {expected}.",
            )

        records = {"available_horses": [], "left_horses": []}
        active_names = set()
        for row_number, row in enumerate(reader, start=2):
            if row.get(None):
                raise ApiError(
                    HTTPStatus.BAD_REQUEST,
                    f"CSV row {row_number} has more values than the header.",
                )
            if all(value in (None, "") for value in row.values()):
                continue

            status = imported_csv_cell(row.get("Status") or "").strip().casefold()
            if status in ("active", "available"):
                destination = "available_horses"
            elif status in ("left", "departed"):
                destination = "left_horses"
            else:
                raise ApiError(
                    HTTPStatus.BAD_REQUEST,
                    f"CSV row {row_number} Status must be Active or Left.",
                )

            horse = {
                field: self.text_field(
                    imported_csv_cell(row.get(field) or ""),
                    field,
                    10000
                    if field == "Vet Notes"
                    else 120
                    if field == "Name"
                    else 10
                    if field in DATE_FIELDS
                    else 30,
                )
                for field in PROFILE_FIELDS
            }
            horse["Name"] = horse["Name"].strip()
            if not horse["Name"]:
                raise ApiError(
                    HTTPStatus.BAD_REQUEST,
                    f"CSV row {row_number} must include a horse name.",
                )
            if destination == "available_horses":
                normalized_name = horse["Name"].casefold()
                if normalized_name in active_names:
                    raise ApiError(
                        HTTPStatus.BAD_REQUEST,
                        f"CSV contains duplicate active horse name '{horse['Name']}'.",
                    )
                active_names.add(normalized_name)

            for field in ("Date of Leaving", "Date of Return"):
                value = self.text_field(
                    imported_csv_cell(row.get(field) or ""),
                    field,
                    10,
                )
                if value:
                    horse[field] = value
            for field in ("Leave Reason", "Return Reason"):
                value = self.text_field(
                    imported_csv_cell(row.get(field) or ""),
                    field,
                    1000,
                )
                if value:
                    horse[field] = value
            records[destination].append(horse)

        if not any(records.values()):
            raise ApiError(
                HTTPStatus.BAD_REQUEST,
                "CSV contains no horse records to import.",
            )
        return records

    def import_csv_data(self):
        _, session = self.require_session()
        if session is None:
            return
        if session["role"] != "editor":
            self.send_json(
                {"error": "Editor access is required for this action."},
                HTTPStatus.FORBIDDEN,
            )
            return
        if not self.verify_csrf(session):
            self.send_json({"error": "Invalid security token."}, HTTPStatus.FORBIDDEN)
            return

        import_mode = self.headers.get("X-Import-Mode", "append")
        if import_mode not in ("append", "overwrite"):
            self.send_json(
                {"error": "Choose whether to append or overwrite horse records."},
                HTTPStatus.BAD_REQUEST,
            )
            return

        try:
            imported = self.parse_csv_records(self.read_csv_body())
            with STATE_LOCK:
                if import_mode == "overwrite":
                    data = imported
                else:
                    data = horse_management.load_data()
                    active_names = {
                        horse["Name"].strip().casefold()
                        for horse in data["available_horses"]
                    }
                    for horse in imported["available_horses"]:
                        normalized_name = horse["Name"].casefold()
                        if normalized_name in active_names:
                            raise ApiError(
                                HTTPStatus.CONFLICT,
                                f"Active horse '{horse['Name']}' already exists. "
                                "Use overwrite mode to replace all records.",
                            )
                        active_names.add(normalized_name)
                    data["available_horses"].extend(imported["available_horses"])
                    data["left_horses"].extend(imported["left_horses"])
                horse_management.save_data(data)
        except ApiError as error:
            self.send_json({"error": str(error)}, error.status)
            return
        except csv.Error as error:
            self.send_json(
                {"error": f"Invalid CSV data: {error}"},
                HTTPStatus.BAD_REQUEST,
            )
            return
        except (OSError, ValueError) as error:
            self.log_error("Unable to import horse data: %s", error)
            self.send_json(
                {"error": "Unable to save imported horse records."},
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        self.send_json({
            "ok": True,
            "available_imported": len(imported["available_horses"]),
            "left_imported": len(imported["left_horses"]),
            "overwritten": import_mode == "overwrite",
        })

    def mutate_horse_data(self):
        _, session = self.require_session()
        if session is None:
            return
        if session["role"] != "editor":
            self.send_json(
                {"error": "Editor access is required for this action."},
                HTTPStatus.FORBIDDEN,
            )
            return
        if not self.verify_csrf(session):
            self.send_json({"error": "Invalid security token."}, HTTPStatus.FORBIDDEN)
            return

        try:
            body = self.read_json_body()
            with STATE_LOCK:
                data = horse_management.load_data()
                self.apply_change(data, body)
                horse_management.save_data(data)
        except ApiError as error:
            self.send_json({"error": str(error)}, error.status)
            return
        except (OSError, ValueError) as error:
            self.log_error("Unable to update horse data: %s", error)
            self.send_json(
                {"error": "Unable to save horse records."},
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )
            return

        self.send_json({"ok": True})

    def apply_change(self, data, body):
        action = body.get("action")
        if action == "add":
            profile = self.normalize_profile(body.get("horse"))
            self.ensure_unique_name(data["available_horses"], profile["Name"])
            data["available_horses"].append(profile)
            return

        if action == "update":
            index = self.record_index(
                body,
                data["available_horses"],
            )
            profile = self.normalize_profile(body.get("horse"))
            self.ensure_unique_name(data["available_horses"], profile["Name"], index)
            data["available_horses"][index].update(profile)
            return

        if action == "leave":
            index = self.record_index(
                body,
                data["available_horses"],
            )
            reason = self.text_field(body.get("reason"), "Leave reason", 1000)
            horse = data["available_horses"][index].copy()
            today = date.today().isoformat()
            horse["date_left"] = today
            horse["Date of Leaving"] = today
            horse["Leave Reason"] = reason
            data["left_horses"].append(horse)
            data["available_horses"].pop(index)
            return

        if action == "return":
            index = self.record_index(body, data["left_horses"])
            profile = self.normalize_profile(body.get("horse"))
            departed_horse = data["left_horses"][index]
            if profile["Name"].casefold() != departed_horse["Name"].casefold():
                raise ApiError(
                    HTTPStatus.BAD_REQUEST,
                    "A returning horse must keep its recorded name.",
                )
            self.ensure_unique_name(data["available_horses"], profile["Name"])
            reason = self.text_field(body.get("reason"), "Return reason", 1000)
            today = date.today().isoformat()
            profile["date_returned"] = today
            profile["Date of Return"] = today
            profile["Return Reason"] = reason
            data["available_horses"].append(profile)
            data["left_horses"].pop(index)
            return

        raise ApiError(HTTPStatus.BAD_REQUEST, "Unknown horse action.")

    def record_index(self, body, records):
        index = body.get("index")
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(records):
            raise ApiError(HTTPStatus.CONFLICT, "The horse list changed. Refresh and try again.")

        expected_name = body.get("expected_name")
        if (
            not isinstance(expected_name, str)
            or records[index].get("Name") != expected_name
        ):
            raise ApiError(HTTPStatus.CONFLICT, "The horse list changed. Refresh and try again.")
        return index

    def normalize_profile(self, profile):
        if not isinstance(profile, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Horse details are required.")

        name = self.text_field(profile.get("Name"), "Horse name", 120).strip()
        if not name:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Horse name is required.")

        clipped = self.text_field(profile.get("Clipped"), "Clipped status", 30).strip()
        if clipped.casefold() not in ("yes", "no"):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Clipped must be Yes or No.")

        result = {"Name": name, "Clipped": "Yes" if clipped.casefold() == "yes" else "No"}
        for field in DATE_FIELDS:
            value = self.text_field(profile.get(field), field, 10)
            if value == "":
                result[field] = ""
                continue
            try:
                parsed_date = date.fromisoformat(value)
            except ValueError as error:
                raise ApiError(
                    HTTPStatus.BAD_REQUEST,
                    f"{field} must be a valid YYYY-MM-DD date.",
                ) from error
            if parsed_date.isoformat() != value:
                raise ApiError(
                    HTTPStatus.BAD_REQUEST,
                    f"{field} must be a valid YYYY-MM-DD date.",
                )
            if field in PAST_DATE_FIELDS and parsed_date > date.today():
                raise ApiError(
                    HTTPStatus.BAD_REQUEST,
                    f"{field} cannot be in the future.",
                )
            result[field] = value

        result["Vet Notes"] = self.text_field(
            profile.get("Vet Notes", ""),
            "Vet notes",
            10000,
        )
        return result

    def text_field(self, value, label, max_length):
        if not isinstance(value, str) or len(value) > max_length:
            raise ApiError(
                HTTPStatus.BAD_REQUEST,
                f"{label} must be text no longer than {max_length} characters.",
            )
        return value

    def ensure_unique_name(self, records, name, except_index=None):
        for index, horse in enumerate(records):
            if index != except_index and horse["Name"].strip().casefold() == name.casefold():
                raise ApiError(
                    HTTPStatus.CONFLICT,
                    "Another active horse already has that name.",
                )


def main():
    parser = argparse.ArgumentParser(
        description="Horse records web interface for use behind an HTTPS reverse proxy."
    )
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--insecure-local-http",
        action="store_true",
        help="Allow non-Secure cookies for localhost development only.",
    )
    args = parser.parse_args()

    if not Path(horse_management.AUTH_FILE).is_file():
        raise SystemExit(
            "Authentication is not set up. Run horse_management.py once to create "
            "the viewer and editor accounts, then start this web app again."
        )

    server = ThreadingHTTPServer(("127.0.0.1", args.port), HorseWebHandler)
    server.secure_cookies = not args.insecure_local_http
    server.allow_insecure_http = args.insecure_local_http
    print(
        f"Horse web interface is listening on 127.0.0.1:{args.port}. "
        "Expose it only through an HTTPS reverse proxy."
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping horse web interface.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
