#! /usr/bin/env python3
import argparse
import getpass
import hashlib
import hmac
import json
import os
import secrets
import shutil
import smtplib
import ssl
import tempfile
from datetime import date, datetime, timedelta
from email.message import EmailMessage

DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "horses.json")
AUTH_FILE = os.path.expanduser("~/.horse_management_auth.json")
FARRIER_PERIOD = 35
FARRIER_REMINDER_DAYS = 7
PASSWORD_HASH_ITERATIONS = 600_000
MIN_PASSWORD_LENGTH = 12
DEFAULT_USER_ROLES = {
    "viewer": "viewer",
    "editor": "editor",
}
HORSE_PROFILE_FIELDS = (
    "Clipped",
    "Farrier",
    "Physio",
    "Chiropractor",
    "Vaccinations",
    "Dentist",
    "Wormed",
    "Vet Notes",
)
HORSE_DATE_FIELDS = (
    "Farrier",
    "Physio",
    "Chiropractor",
    "Vaccinations",
    "Dentist",
    "Wormed",
)

def load_data():
    if not os.path.exists(DATA_FILE):
        data = {
            "available_horses": [],
            "left_horses": []
        }
        save_data(data)
        return data

    try:
        with open(DATA_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, dict):
            raise ValueError("Horse data must be a JSON object.")
        data.setdefault("available_horses", [])
        data.setdefault("left_horses", [])
        if not all(
            isinstance(data[key], list)
            and all(
                isinstance(horse, dict)
                and isinstance(horse.get("Name"), str)
                and bool(horse["Name"].strip())
                for horse in data[key]
            )
            for key in ("available_horses", "left_horses")
        ):
            raise ValueError(
                "Horse data must contain lists of named horse records for "
                "'available_horses' and 'left_horses'."
            )

        return data

    except (json.JSONDecodeError, OSError, ValueError) as error:
        print(f"Error reading horses file: {error}")
        print("Please check horses.json before continuing.")
        raise


def save_data(data):
    directory = os.path.dirname(os.path.abspath(DATA_FILE))
    temporary_path = None
    try:
        descriptor, temporary_path = tempfile.mkstemp(
            prefix=".horses_",
            suffix=".tmp",
            dir=directory,
        )
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=4, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, DATA_FILE)
        temporary_path = None
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
    return True


def create_backup():
    if not os.path.isfile(DATA_FILE):
        print("No horse data file is available to back up.")
        return None

    backup_dir = os.path.join(os.path.dirname(os.path.abspath(DATA_FILE)), "backups")
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_file = os.path.join(backup_dir, f"horses_{timestamp}.json")

    try:
        os.makedirs(backup_dir, exist_ok=True)
        shutil.copy2(DATA_FILE, backup_file)
    except OSError as error:
        print(f"Could not create backup: {error}")
        return None

    print(f"Backup created: {backup_file}")
    return backup_file


def hash_password(password, salt):
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PASSWORD_HASH_ITERATIONS,
    )


def setup_authentication():
    print(
        "First-time account setup. Choose new, unique passwords of at least "
        "12 characters; do not reuse passwords shared in chat."
    )
    users = {}
    passwords = []

    for username, role in DEFAULT_USER_ROLES.items():
        while True:
            password = getpass.getpass(f"Set password for {username}: ")
            confirmation = getpass.getpass(f"Confirm password for {username}: ")
            if password != confirmation:
                print("Passwords do not match.")
            elif len(password) < MIN_PASSWORD_LENGTH:
                print(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
            elif password in passwords:
                print("Use a different password for each account.")
            else:
                break

        salt = secrets.token_bytes(16)
        users[username.casefold()] = {
            "role": role,
            "salt": salt.hex(),
            "password_hash": hash_password(password, salt).hex(),
        }
        passwords.append(password)

    descriptor = os.open(
        AUTH_FILE,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        json.dump({"users": users}, file, indent=2)


def load_authentication(create_if_missing=True):
    if not os.path.exists(AUTH_FILE):
        if create_if_missing:
            setup_authentication()
        else:
            raise RuntimeError("Authentication file does not exist.")

    try:
        with open(AUTH_FILE, "r", encoding="utf-8") as file:
            auth_data = json.load(file)
    except (json.JSONDecodeError, OSError) as error:
        raise RuntimeError(f"Unable to read authentication file: {error}") from error

    users = auth_data.get("users") if isinstance(auth_data, dict) else None
    required_users = {
        username.casefold(): role
        for username, role in DEFAULT_USER_ROLES.items()
    }
    if not isinstance(users, dict) or not required_users.keys() <= users.keys():
        raise RuntimeError("Authentication file has an invalid user configuration.")

    for username, account in users.items():
        if (
            not isinstance(username, str)
            or not username
            or not isinstance(account, dict)
            or account.get("role") not in ("viewer", "editor")
            or not isinstance(account.get("salt"), str)
            or not isinstance(account.get("password_hash"), str)
        ):
            raise RuntimeError("Authentication file has an invalid user configuration.")

    for username, role in required_users.items():
        if users[username].get("role") != role:
            raise RuntimeError("Authentication file has an invalid user configuration.")

    os.chmod(AUTH_FILE, 0o600)
    return users


def add_user(role):
    if not require_editor(role):
        return

    users = load_authentication()
    username = input("New username: ").strip().casefold()
    if not username or any(character.isspace() for character in username):
        print("Username cannot be empty or contain spaces.")
        return
    if username in users:
        print("That username already exists.")
        return

    new_role = input("Role (viewer/editor): ").strip().casefold()
    if new_role not in ("viewer", "editor"):
        print("Role must be viewer or editor.")
        return

    while True:
        password = getpass.getpass("New password (minimum 12 characters): ")
        confirmation = getpass.getpass("Confirm new password: ")
        if password != confirmation:
            print("Passwords do not match.")
        elif len(password) < MIN_PASSWORD_LENGTH:
            print(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
        else:
            break

    salt = secrets.token_bytes(16)
    users[username] = {
        "role": new_role,
        "salt": salt.hex(),
        "password_hash": hash_password(password, salt).hex(),
    }
    os.chmod(AUTH_FILE, 0o600)
    with open(AUTH_FILE, "w", encoding="utf-8") as file:
        json.dump({"users": users}, file, indent=2)

    print(f"Added {new_role} user {username}.")


def authenticate():
    users = load_authentication()
    for _ in range(3):
        username = input("Username: ").strip().casefold()
        password = getpass.getpass("Password: ")
        account = users.get(username)
        if account is not None:
            salt = bytes.fromhex(account["salt"])
            expected_hash = bytes.fromhex(account["password_hash"])
            actual_hash = hash_password(password, salt)
            if hmac.compare_digest(actual_hash, expected_hash):
                return account["role"]
        print("Invalid username or password.")

    raise SystemExit("Too many failed sign-in attempts.")


def require_editor(role):
    if role != "editor":
        print("Editor access is required for this action.")
        return False
    return True


def format_date(date_string):
    if not date_string:
        return "Not returned"

    try:
        parsed_date = date.fromisoformat(date_string)
    except (TypeError, ValueError):
        return f"Invalid date: {date_string}"
    return parsed_date.strftime("%d/%m/%Y")

def ask_date(prompt, default=None, allow_future=True):
    while True:
        default_text = f" [{default.isoformat()}]" if default else ""
        value = input(f"{prompt} (YYYY-MM-DD){default_text}: ").strip()

        if not value:
            if default:
                parsed_date = default
            else:
                print("A date is required. Please use YYYY-MM-DD.")
                continue
        else:
            try:
                parsed_date = date.fromisoformat(value)
                if parsed_date.isoformat() != value:
                    raise ValueError
            except ValueError:
                print("Invalid date. Please use YYYY-MM-DD.")
                continue

        if not allow_future and parsed_date > date.today():
            print("This date cannot be in the future.")
            continue

        return parsed_date.isoformat()


def existing_date_or_none(value, allow_future=True):
    try:
        parsed_date = date.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed_date.isoformat() != value:
        return None
    if not allow_future and parsed_date > date.today():
        return None
    return parsed_date


def add_horse(data, role):
    if not require_editor(role):
        return

    print("\n========== ADD NEW HORSE ==========")

    add_horse = input("Enter Name of the horse: ").strip()
    if not add_horse:
        print("The name of the horse is required. Please try again.")
        return
    if find_horse(data, add_horse):
        print("This Horse already exists in the catalogue.")
        return

    clipped = input("Enter Clipped (Yes/No): ").strip()
    today = date.today()
    farrier_due = ask_date(
        "Enter Farrier Due Date",
        today + timedelta(days=FARRIER_PERIOD)
    )
    last_seen_physio = ask_date(
        "Enter the date when the horse last saw the Physio",
        today,
        allow_future=False,
    )
    last_seen_chiropractor = ask_date(
        "Enter the date when the horse last saw the Chiropractor",
        today,
        allow_future=False,
    )
    vaccinations_due = ask_date(
        "Enter the due date for its next vaccination",
        today
    )
    dentist = ask_date(
        "When did the horse last see the dentist",
        today,
        allow_future=False,
    )
    wormed = ask_date(
        "When was the horse last wormed",
        today,
        allow_future=False,
    )
    vet_notes = input("Add any VET notes: ").strip()


    horse = {
        "Name": add_horse,
        "Clipped": clipped,
        "Farrier": farrier_due,
        "Physio": last_seen_physio,
        "Chiropractor": last_seen_chiropractor,
        "Vaccinations": vaccinations_due,
        "Dentist": dentist,
        "Wormed": wormed,
        "Vet Notes": vet_notes
    }

    data["available_horses"].append(horse)

    save_data(data)

    print("\nHorse successfully added!")
    print(f"Name: {add_horse}")

def horse_left(data, role):
    if not require_editor(role):
        return

    print("\n========== HORSE HAS LEFT ==========")

    add_horse = input("Enter the name of the Horse: ").strip()

    horse = find_horse(data, add_horse)

    if horse is None:
        print("The horse is not registered in this system")
        return

    date_left = date.today()

    left = horse.copy()
    left.update({
        "date_left": date_left.isoformat(),
        "Leave Reason": input("Enter the reason for leaving: ").strip(),
        "Date of Leaving": date_left.isoformat()
    })

    data["left_horses"].append(left)
    data["available_horses"].remove(horse)

    save_data(data)

    print("\nHorse moved to the departed list!")

def ask_non_empty(prompt, current=None):
    while True:
        value = input(prompt).strip()
        if value:
            return value
        if current is not None:
            return current
        print("This field cannot be empty. Please try again.")

def find_horse(data, name):
    for horse in data.get("available_horses", []):
        if horse["Name"].strip().lower() == name.strip().lower():
            return horse
    return None

def print_header(title):
    print("\n" + "=" * 40)
    print(title)
    print("=" * 40)

def view_all_horses(data):
    print_header("ALL HORSES")
    horses = data.get("available_horses", [])
    if not horses:
        print("No horses are currently on file.")
        return
    print(f"Total Horses: {len(horses)}\n")
    for number, horse in enumerate(horses, start=1):
        print(f"{number}. {horse['Name']}")
        display_horse(horse)


def display_horse(horse):
    print(f"  Name       : {horse['Name']}")
    print(f"  Clipped    : {horse['Clipped']}")
    print(f"  Farrier    : {horse['Farrier']}")
    print(f"  Physio     : {horse['Physio']}")
    print(f"  Chiropractor : {horse['Chiropractor']}")
    print(f"  Vaccinations : {horse['Vaccinations']}")
    print(f"  Dentist    : {horse['Dentist']}")
    print(f"  Wormed     : {horse['Wormed']}")
    print(f"  Vet Notes  : {horse['Vet Notes']}")


def send_farrier_reminders(data, today=None):
    today = today or date.today()
    due_horses = []

    for horse in data.get("available_horses", []):
        farrier_date = horse.get("Farrier")
        if not farrier_date:
            continue

        try:
            due_date = date.fromisoformat(farrier_date)
            if due_date.isoformat() != farrier_date:
                raise ValueError
        except (TypeError, ValueError):
            print(
                f"Skipping farrier reminder for {horse.get('Name', 'unknown horse')}: "
                f"invalid Farrier date {farrier_date!r}."
            )
            continue

        if (
            due_date == today + timedelta(days=FARRIER_REMINDER_DAYS)
            and horse.get("farrier_reminder_sent_for") != due_date.isoformat()
        ):
            due_horses.append((horse, due_date))

    if not due_horses:
        print("No farrier reminders due today.")
        return

    smtp_host = os.environ.get("SMTP_HOST")
    recipient = os.environ.get("SMTP_TO")
    username = os.environ.get("SMTP_USERNAME")
    password = os.environ.get("SMTP_PASSWORD")
    sender = os.environ.get("SMTP_FROM") or username
    if not smtp_host or not recipient or not sender:
        raise RuntimeError(
            "Set SMTP_HOST, SMTP_TO, and SMTP_FROM (or SMTP_USERNAME) "
            "to send farrier reminders."
        )
    if bool(username) != bool(password):
        raise RuntimeError("Set both SMTP_USERNAME and SMTP_PASSWORD, or neither.")

    try:
        smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    except ValueError as error:
        raise RuntimeError("SMTP_PORT must be a valid port number.") from error

    message = EmailMessage()
    message["Subject"] = "Farrier due date reminder"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        "The following horses are due to see the farrier in one week:\n\n"
        + "\n".join(
            f"- {horse['Name']}: {due_date.strftime('%d/%m/%Y')}"
            for horse, due_date in due_horses
        )
    )

    with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
        server.ehlo()
        server.starttls(context=ssl.create_default_context())
        server.ehlo()
        if username and password:
            server.login(username, password)
        server.send_message(message)

    for horse, due_date in due_horses:
        horse["farrier_reminder_sent_for"] = due_date.isoformat()
    save_data(data)
    print(f"Sent farrier reminders for {len(due_horses)} horse(s).")


def update_horse(data, role):
    if not require_editor(role):
        return

    print_header("UPDATE HORSE DETAILS")
    add_horse = input("Enter Horse name to update: ").strip()
    horse = find_horse(data, add_horse)

    if horse is None:
        print("Horse not found.")
        return

    print("\nCurrent details:")
    display_horse(horse)
    print("\nPress Enter to keep an existing value.")

    new_name = ask_non_empty(f"Name [{horse['Name']}]: ", horse["Name"])
    duplicate = find_horse(data, new_name)
    if duplicate is not None and duplicate is not horse:
        print("Another horse already has that name.")
        return

    horse["Name"] = new_name
    horse["Clipped"] = ask_non_empty(
        f"Clipped [{horse['Clipped']}]: ", horse["Clipped"])
    for field in HORSE_DATE_FIELDS:
        allow_future = field in ("Farrier", "Vaccinations")
        horse[field] = ask_date(
            field,
            existing_date_or_none(horse.get(field), allow_future=allow_future),
            allow_future=allow_future,
        )
    horse["Vet Notes"] = ask_non_empty(
        f"Vet Notes [{horse['Vet Notes']}]: ", horse["Vet Notes"])

    if save_data(data):
        print("\nHorse updated successfully.")

def display_left_horses(data):
    print_header("LEFT HORSES")
    left_horses = data.get("left_horses", [])
    if not left_horses:
        print("No horses have left.")
        return
    print(f"Total Left Horses: {len(left_horses)}\n")
    for number, horse in enumerate(left_horses, start=1):
        print(f"{number}. {horse['Name']}")
        print(f"  Leave Reason: {horse.get('Leave Reason', 'N/A')}")
    
        print(f"  Date of Leaving: {format_date(horse.get('Date of Leaving'))}")
        print("-" * 40)

def display_available_horses(data):
    print_header("AVAILABLE HORSES")
    available_horses = data.get("available_horses", [])
    if not available_horses:
        print("No horses are currently available.")
        return
    print(f"Total Available Horses: {len(available_horses)}\n")
    for number, horse in enumerate(available_horses, start=1):
        print(f"{number}. {horse['Name']}")
        display_horse(horse)
        print("-" * 40)

def return_horse(data, role):
    if not require_editor(role):
        return

    print("\n========== RETURN HORSE ==========")

    add_horse = input("Enter the name of the Horse: ").strip()

    matching_horses = [
        departed_horse
        for departed_horse in data.get("left_horses", [])
        if departed_horse["Name"].strip().casefold() == add_horse.casefold()
    ]
    horse = next(
        (
            departed_horse
            for departed_horse in reversed(matching_horses)
            if all(field in departed_horse for field in HORSE_PROFILE_FIELDS)
        ),
        matching_horses[-1] if matching_horses else None,
    )

    if horse is None:
        print("The horse is not registered in the departed list.")
        return

    date_returned = date.today()
    return_reason = input("Enter the reason for returning: ").strip()

    if not all(field in horse for field in HORSE_PROFILE_FIELDS):
        print("Horse details are not stored for this departure. Please re-enter them.")
        returned = {
            "Name": horse["Name"],
            "Clipped": input("Enter Clipped (Yes/No): ").strip(),
            "Farrier": ask_date(
                "Enter Farrier Due Date",
                date_returned + timedelta(days=FARRIER_PERIOD),
            ),
            "Physio": ask_date(
                "Enter the date last seen by the Physio",
                date_returned,
                allow_future=False,
            ),
            "Chiropractor": ask_date(
                "Enter the date last seen by the Chiropractor",
                date_returned,
                allow_future=False,
            ),
            "Vaccinations": ask_date("Enter the next vaccination due date", date_returned),
            "Dentist": ask_date(
                "Enter the date last seen by the dentist",
                date_returned,
                allow_future=False,
            ),
            "Wormed": ask_date(
                "Enter the date last wormed",
                date_returned,
                allow_future=False,
            ),
            "Vet Notes": input("Add any VET notes: ").strip(),
        }
    else:
        returned = {
            key: value
            for key, value in horse.items()
            if key not in (
                "date_left",
                "Leave Reason",
                "Date of Leaving",
                "date_returned",
                "Return Reason",
                "Date of Return",
            )
        }

    for field in HORSE_DATE_FIELDS:
        allow_future = field in ("Farrier", "Vaccinations")
        if existing_date_or_none(
            returned.get(field),
            allow_future=allow_future,
        ) is None:
            print(f"The stored {field} date is missing or invalid; please re-enter it.")
            returned[field] = ask_date(
                f"Enter a valid {field} date",
                allow_future=allow_future,
            )

    returned["date_returned"] = date_returned.isoformat()
    returned["Return Reason"] = return_reason
    returned["Date of Return"] = date_returned.isoformat()

    data["available_horses"].append(returned)
    departure_index = next(
        index
        for index, departed_horse in enumerate(data["left_horses"])
        if departed_horse is horse
    )
    data["left_horses"].pop(departure_index)

    save_data(data)

    print("\nHorse moved back to the available list!")

def main_menu(data, role):
    while True:
        print_header("HORSE MANAGEMENT")
        if role == "editor":
            print("1. Add horse")
            print("2. Update horse")
            print("3. Record horse as left")
        print("4. View all Horses ")
        print("5. View Left Horses")
        print("6. View Available Horses")
        if role == "editor":
            print("7. Return Horse")
            print("8. Add User")
        print("9. Create data backup")
        print("0. Exit program")

        choice = input("\nChoose an option: ").strip()

        if role == "editor" and choice == "1":
            add_horse(data, role)
        elif role == "editor" and choice == "2":
            update_horse(data, role)
        elif role == "editor" and choice == "3":
            horse_left(data, role)
        elif choice == "4":
            view_all_horses(data)
        elif choice == "5":
            display_left_horses(data)
        elif choice == "6":
            display_available_horses(data)
        elif role == "editor" and choice == "7":
            return_horse(data, role)
        elif role == "editor" and choice == "8":
            add_user(role)
        elif choice == "9":
            create_backup()
        elif choice == "0":
            print("\nGoodbye!")
            break
        else:
            print("Invalid option for this account.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Horse management")
    parser.add_argument(
        "--send-farrier-reminders",
        action="store_true",
        help="Send email reminders for farrier dates seven days away.",
    )
    args = parser.parse_args()
    if args.send_farrier_reminders:
        data = load_data()
        send_farrier_reminders(data)
    else:
        role = authenticate()
        data = load_data()
        main_menu(data, role)
