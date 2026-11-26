const loginScreen = document.querySelector("#login-screen");
const loginForm = document.querySelector("#login-form");
const loginMessage = document.querySelector("#login-message");
const appScreen = document.querySelector("#app-screen");
const accountLabel = document.querySelector("#account-label");
const editorTools = document.querySelector("#editor-tools");
const horseForm = document.querySelector("#horse-form");
const horseFormTitle = document.querySelector("#horse-form-title");
const horseFormMessage = document.querySelector("#horse-form-message");
const saveHorseButton = document.querySelector("#save-horse-button");
const returnReasonField = document.querySelector("#return-reason-field");
const leaveDialog = document.querySelector("#leave-dialog");
const leaveForm = document.querySelector("#leave-form");
const leaveMessage = document.querySelector("#leave-message");
const overviewTab = document.querySelector("#overview-tab");
const activeTab = document.querySelector("#active-tab");
const leftTab = document.querySelector("#left-tab");
const overviewPanel = document.querySelector("#overview-panel");
const activePanel = document.querySelector("#active-panel");
const leftPanel = document.querySelector("#left-panel");
const overviewContent = document.querySelector("#overview-content");
const activeContent = document.querySelector("#active-content");
const leftContent = document.querySelector("#left-content");
const activeCount = document.querySelector("#active-count");
const leftCount = document.querySelector("#left-count");
const statusMessage = document.querySelector("#status-message");
const importCsvButton = document.querySelector("#import-csv-button");
const csvFileInput = document.querySelector("#csv-file-input");
const csvImportDialog = document.querySelector("#csv-import-dialog");
const csvImportForm = document.querySelector("#csv-import-form");
const csvImportFileName = document.querySelector("#csv-import-file-name");
const csvImportMessage = document.querySelector("#csv-import-message");
const confirmCsvImportButton = document.querySelector("#confirm-csv-import");

const tabs = [overviewTab, activeTab, leftTab];
const panels = [overviewPanel, activePanel, leftPanel];
const dateFields = [
  "Farrier",
  "Physio",
  "Chiropractor",
  "Vaccinations",
  "Dentist",
  "Wormed",
];
const lastSeenFields = new Set(["Physio", "Chiropractor", "Dentist", "Wormed"]);
const dateDisplayFields = new Set([
  ...dateFields,
  "Date of Leaving",
  "Date of Return",
]);
const overviewFields = [
  ["Horse", "Name"],
  ["Clipped", "Clipped"],
  ["Farrier due", "Farrier"],
  ["Last physio", "Physio"],
  ["Last chiropractor", "Chiropractor"],
  ["Vaccinations due", "Vaccinations"],
  ["Last dentist", "Dentist"],
  ["Last wormed", "Wormed"],
  ["Vet notes", "Vet Notes"],
];

let session = null;
let records = { available_horses: [], left_horses: [] };
let horseFormMode = null;
let leavingHorse = null;
let csvFileToImport = null;

async function requestJson(path, options = {}) {
  const method = options.method || "GET";
  const headers = { Accept: "application/json" };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (method !== "GET" && options.csrf !== false && session?.csrf_token) {
    headers["X-CSRF-Token"] = session.csrf_token;
  }

  const response = await fetch(path, {
    method,
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    credentials: "same-origin",
    cache: "no-store",
  });
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error("The server returned an invalid response.");
  }

  if (response.status === 401 && path !== "/api/login") {
    showLogin();
  }
  if (!response.ok) {
    throw new Error(data.error || "The request could not be completed.");
  }
  return data;
}

function showLogin() {
  session = null;
  loginScreen.hidden = false;
  appScreen.hidden = true;
  loginForm.elements.password.value = "";
  loginMessage.textContent = "";
}

function showApplication(userSession) {
  session = userSession;
  loginScreen.hidden = true;
  appScreen.hidden = false;
  setTab(overviewTab);
  accountLabel.textContent = `${session.username} · ${session.role}`;
  editorTools.hidden = session.role !== "editor";
  importCsvButton.hidden = session.role !== "editor";
  loadHorseRecords();
}

function setTab(selectedTab) {
  const selectedIndex = tabs.indexOf(selectedTab);
  tabs.forEach((tab, index) => {
    const isSelected = index === selectedIndex;
    tab.classList.toggle("is-active", isSelected);
    tab.setAttribute("aria-selected", String(isSelected));
    tab.tabIndex = isSelected ? 0 : -1;
    panels[index].hidden = !isSelected;
  });
}

function isValidIsoDate(value) {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!parts) {
    return false;
  }
  const year = Number(parts[1]);
  const month = Number(parts[2]);
  const day = Number(parts[3]);
  const leapYear = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const daysInMonth = [
    31,
    leapYear ? 29 : 28,
    31,
    30,
    31,
    30,
    31,
    31,
    30,
    31,
    30,
    31,
  ];
  return year > 0 && month > 0 && month <= 12 && day > 0 && day <= daysInMonth[month - 1];
}

function displayValue(value, field) {
  if (value === null || value === undefined || value === "") {
    return "Not recorded";
  }

  if (dateDisplayFields.has(field) && typeof value === "string") {
    if (!isValidIsoDate(value)) {
      return `Invalid date: ${value}`;
    }
    const [year, month, day] = value.split("-");
    return `${day}/${month}/${year}`;
  }

  return String(value);
}

function makeEmptyState(message) {
  const element = document.createElement("p");
  element.className = "empty-state";
  element.textContent = message;
  return element;
}

function makeDetailList(horse, fields) {
  const list = document.createElement("dl");
  list.className = "detail-grid";

  fields.forEach(([label, key]) => {
    const item = document.createElement("div");
    item.className = "detail-item";

    const term = document.createElement("dt");
    term.textContent = label;
    const value = document.createElement("dd");
    value.textContent = displayValue(horse[key], key);

    item.append(term, value);
    list.append(item);
  });
  return list;
}

function renderActiveHorses(horses) {
  activeContent.replaceChildren();

  if (horses.length === 0) {
    activeContent.append(makeEmptyState("There are no active horses to display."));
    document.querySelector("#edit-horse-button").disabled = true;
    document.querySelector("#leave-horse-button").disabled = true;
    return;
  }

  document.querySelector("#edit-horse-button").disabled = false;
  document.querySelector("#leave-horse-button").disabled = false;
  const picker = document.createElement("div");
  picker.className = "horse-picker";
  const label = document.createElement("label");
  label.htmlFor = "active-horse-select";
  label.textContent = "Choose an active horse";

  const select = document.createElement("select");
  select.id = "active-horse-select";
  horses.forEach((horse, index) => {
    const option = document.createElement("option");
    option.value = String(index);
    option.textContent = displayValue(horse.Name, "Name");
    select.append(option);
  });
  picker.append(label, select);

  const details = document.createElement("div");
  details.setAttribute("aria-live", "polite");

  function showSelectedHorse() {
    const horse = horses[Number(select.value)];
    if (!horse) {
      details.replaceChildren(makeEmptyState("Select a horse to view its record."));
      return;
    }

    const card = document.createElement("article");
    card.className = "detail-card";
    const heading = document.createElement("h3");
    heading.textContent = displayValue(horse.Name, "Name");
    card.append(
      heading,
      makeDetailList(horse, [
        ["Clipped", "Clipped"],
        ["Farrier due", "Farrier"],
        ["Last physio", "Physio"],
        ["Last chiropractor", "Chiropractor"],
        ["Vaccinations due", "Vaccinations"],
        ["Last dentist", "Dentist"],
        ["Last wormed", "Wormed"],
        ["Vet notes", "Vet Notes"],
      ]),
    );
    details.replaceChildren(card);
  }

  select.addEventListener("change", showSelectedHorse);
  showSelectedHorse();
  activeContent.append(picker, details);
}

function renderHorseOverview(horses) {
  overviewContent.replaceChildren();

  if (horses.length === 0) {
    overviewContent.append(makeEmptyState("There are no active horses to display."));
    return;
  }

  const tableContainer = document.createElement("div");
  tableContainer.className = "overview-table-container";
  tableContainer.tabIndex = 0;
  tableContainer.setAttribute("role", "region");
  tableContainer.setAttribute("aria-label", "All available horse details");

  const table = document.createElement("table");
  table.className = "overview-table";
  const caption = document.createElement("caption");
  caption.textContent = `${horses.length} available ${
    horses.length === 1 ? "horse" : "horses"
  }`;
  table.append(caption);

  const header = document.createElement("thead");
  const headerRow = document.createElement("tr");
  overviewFields.forEach(([label]) => {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = label;
    headerRow.append(cell);
  });
  header.append(headerRow);
  table.append(header);

  const body = document.createElement("tbody");
  horses.forEach((horse) => {
    const row = document.createElement("tr");
    overviewFields.forEach(([, key]) => {
      const cell = document.createElement("td");
      cell.textContent = displayValue(horse[key], key);
      if (key === "Name") {
        cell.className = "overview-horse-name";
      } else if (key === "Vet Notes") {
        cell.className = "overview-vet-notes";
      }
      row.append(cell);
    });
    body.append(row);
  });
  table.append(body);
  tableContainer.append(table);
  overviewContent.append(tableContainer);
}

function renderLeftHorses(horses) {
  leftContent.replaceChildren();

  if (horses.length === 0) {
    leftContent.append(makeEmptyState("There are no departed horses to display."));
    return;
  }

  const list = document.createElement("div");
  list.className = "left-horse-list";

  horses.forEach((horse, index) => {
    const card = document.createElement("article");
    card.className = "left-horse-card";

    const information = document.createElement("div");
    const heading = document.createElement("h3");
    heading.textContent = displayValue(horse.Name, "Name");
    const reason = document.createElement("p");
    reason.textContent = horse["Leave Reason"]
      ? `Reason: ${String(horse["Leave Reason"])}`
      : "No departure reason recorded.";
    information.append(heading, reason);

    const actions = document.createElement("div");
    actions.className = "left-horse-actions";
    const departureDate = document.createElement("span");
    departureDate.textContent = `Date left: ${displayValue(
      horse["Date of Leaving"] || horse.date_left,
      "Date of Leaving",
    )}`;
    actions.append(departureDate);

    if (session.role === "editor") {
      const returnButton = document.createElement("button");
      returnButton.className = "refresh-button";
      returnButton.type = "button";
      returnButton.textContent = "Return to active";
      returnButton.addEventListener("click", () => {
        setTab(activeTab);
        openHorseForm("return", index, horse);
      });
      actions.append(returnButton);
    }

    card.append(information, actions);
    list.append(card);
  });

  leftContent.append(list);
}

async function loadHorseRecords() {
  statusMessage.textContent = "";
  overviewContent.replaceChildren(makeEmptyState("Loading horse records…"));
  activeContent.replaceChildren(makeEmptyState("Loading horse records…"));
  leftContent.replaceChildren(makeEmptyState("Loading horse records…"));

  try {
    const data = await requestJson("/api/horses");
    if (
      !data
      || !Array.isArray(data.available_horses)
      || !Array.isArray(data.left_horses)
    ) {
      throw new Error("The horse data has an unexpected format.");
    }

    records = data;
    activeCount.textContent = String(records.available_horses.length);
    leftCount.textContent = String(records.left_horses.length);
    renderHorseOverview(records.available_horses);
    renderActiveHorses(records.available_horses);
    renderLeftHorses(records.left_horses);
    return true;
  } catch (error) {
    if (!session) {
      return false;
    }
    overviewContent.replaceChildren(makeEmptyState("Horse records could not be loaded."));
    activeContent.replaceChildren(makeEmptyState("Horse records could not be loaded."));
    leftContent.replaceChildren(makeEmptyState("Horse records could not be loaded."));
    statusMessage.textContent = error instanceof Error
      ? error.message
      : "An unexpected error occurred while loading horse records.";
    activeCount.textContent = "—";
    leftCount.textContent = "—";
    return false;
  }
}

async function exportHorseRecords() {
  statusMessage.textContent = "";
  try {
    const response = await fetch("/api/export", {
      headers: { Accept: "text/csv" },
      credentials: "same-origin",
      cache: "no-store",
    });
    if (response.status === 401) {
      showLogin();
    }
    if (!response.ok) {
      let data;
      try {
        data = await response.json();
      } catch {
        throw new Error("The server returned an invalid response.");
      }
      throw new Error(data.error || "The CSV export could not be completed.");
    }

    const downloadUrl = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = downloadUrl;
    link.download = "horse_records.csv";
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(downloadUrl), 1000);
  } catch (error) {
    statusMessage.textContent = error instanceof Error
      ? error.message
      : "Could not export horse records.";
  }
}

function openCsvImportDialog() {
  csvFileInput.value = "";
  csvFileInput.click();
}

function selectCsvFile() {
  const [file] = csvFileInput.files;
  if (!file) {
    return;
  }

  csvFileToImport = file;
  csvImportFileName.textContent = `Selected file: ${file.name}`;
  csvImportMessage.textContent = "";
  csvImportDialog.showModal();
}

async function importHorseRecords(event) {
  event.preventDefault();
  if (!csvFileToImport) {
    csvImportMessage.textContent = "Choose a CSV file to import.";
    return;
  }
  if (csvFileToImport.size > 64 * 1024) {
    csvImportMessage.textContent = "CSV files must be 64 KB or smaller.";
    return;
  }

  const importMode = csvImportForm.querySelector(
    'input[name="import-mode"]:checked',
  ).value;
  confirmCsvImportButton.disabled = true;
  csvImportMessage.textContent = "";
  try {
    const response = await fetch("/api/import", {
      method: "POST",
      headers: {
        "Content-Type": "text/csv; charset=utf-8",
        "X-CSRF-Token": session.csrf_token,
        "X-Import-Mode": importMode,
      },
      body: csvFileToImport,
      credentials: "same-origin",
      cache: "no-store",
    });
    let data;
    try {
      data = await response.json();
    } catch {
      throw new Error("The server returned an invalid response.");
    }
    if (response.status === 401) {
      showLogin();
    }
    if (!response.ok) {
      throw new Error(data.error || "The CSV import could not be completed.");
    }

    csvImportDialog.close();
    csvFileToImport = null;
    csvFileInput.value = "";
    const loaded = await loadHorseRecords();
    if (loaded) {
      const importedCount = data.available_imported + data.left_imported;
      const importedLabel = importedCount === 1 ? "horse record" : "horse records";
      statusMessage.textContent = data.overwritten
        ? `Replaced all horse records with ${importedCount} imported ${importedLabel}.`
        : `Added ${importedCount} ${importedLabel}.`;
    }
  } catch (error) {
    csvImportMessage.textContent = error instanceof Error
      ? error.message
      : "Could not import horse records.";
  } finally {
    confirmCsvImportButton.disabled = false;
  }
}

function setFormValue(name, value) {
  horseForm.elements.namedItem(name).value = value ?? "";
}

function setMissingDate(field, missing) {
  const dateInput = horseForm.elements.namedItem(field);
  const missingCheckbox = document.querySelector(`#${dateInput.id}-missing`);
  missingCheckbox.checked = missing;
  dateInput.disabled = missing;
  dateInput.required = false;
  if (missing) {
    dateInput.value = "";
  }
}

function openHorseForm(action, index = null, horse = {}) {
  horseFormMode = { action, index, expectedName: horse.Name || "" };
  horseForm.reset();
  horseFormMessage.textContent = "";
  horseFormTitle.textContent = {
    add: "Add horse",
    update: "Edit horse details",
    return: "Return horse to active list",
  }[action];
  saveHorseButton.textContent = {
    add: "Add horse",
    update: "Save changes",
    return: "Return horse",
  }[action];
  returnReasonField.hidden = action !== "return";

  setFormValue("Name", horse.Name || "");
  const clipped = String(horse.Clipped || "").toLowerCase();
  setFormValue("Clipped", clipped === "no" || clipped === "n" ? "No" : "Yes");
  dateFields.forEach((field) => {
    const value = horse[field];
    const validValue = typeof value === "string" && isValidIsoDate(value) ? value : "";
    setFormValue(field, validValue);
    setMissingDate(field, validValue === "");
    const dateInput = horseForm.elements.namedItem(field);
    const missingCheckbox = document.querySelector(`#${dateInput.id}-missing`);
    missingCheckbox.onchange = () => {
      if (missingCheckbox.checked) {
        dateInput.value = "";
      }
      dateInput.disabled = missingCheckbox.checked;
    };
  });
  setFormValue("Vet Notes", horse["Vet Notes"] || "");
  setFormValue("reason", "");

  const nameInput = horseForm.elements.namedItem("Name");
  nameInput.readOnly = action === "return";
  const today = new Date();
  const todayLocal = new Date(today.getTime() - today.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 10);
  lastSeenFields.forEach((field) => {
    horseForm.elements.namedItem(field).max = todayLocal;
  });

  horseForm.hidden = false;
  horseForm.scrollIntoView({ behavior: "smooth", block: "start" });
}

function closeHorseForm() {
  horseForm.hidden = true;
  horseForm.reset();
  horseFormMode = null;
}

function horseProfileFromForm() {
  const formData = new FormData(horseForm);
  return {
    Name: formData.get("Name"),
    Clipped: formData.get("Clipped"),
    Farrier: horseForm.elements.namedItem("Farrier").value,
    Physio: horseForm.elements.namedItem("Physio").value,
    Chiropractor: horseForm.elements.namedItem("Chiropractor").value,
    Vaccinations: horseForm.elements.namedItem("Vaccinations").value,
    Dentist: horseForm.elements.namedItem("Dentist").value,
    Wormed: horseForm.elements.namedItem("Wormed").value,
    "Vet Notes": formData.get("Vet Notes") || "",
  };
}

async function saveHorse(event) {
  event.preventDefault();
  if (!horseFormMode || !horseForm.reportValidity()) {
    return;
  }

  const { action, index, expectedName } = horseFormMode;
  const payload = {
    action,
    horse: horseProfileFromForm(),
  };
  if (action === "update" || action === "return") {
    payload.index = index;
    payload.expected_name = expectedName;
  }
  if (action === "return") {
    payload.reason = horseForm.elements.namedItem("reason").value;
  }

  saveHorseButton.disabled = true;
  horseFormMessage.textContent = "";
  try {
    await requestJson("/api/horses", { method: "POST", body: payload });
    closeHorseForm();
    const loaded = await loadHorseRecords();
    statusMessage.textContent = loaded ? "Horse records saved." : "";
  } catch (error) {
    horseFormMessage.textContent = error instanceof Error
      ? error.message
      : "Could not save horse details.";
  } finally {
    saveHorseButton.disabled = false;
  }
}

function openLeaveDialog() {
  const select = document.querySelector("#active-horse-select");
  if (!select) {
    return;
  }
  const index = Number(select.value);
  const horse = records.available_horses[index];
  if (!horse) {
    return;
  }
  leavingHorse = { index, expectedName: horse.Name };
  document.querySelector("#leave-horse-label").textContent =
    `Move ${horse.Name} from active horses to left horses?`;
  leaveForm.elements.namedItem("reason").value = "";
  leaveMessage.textContent = "";
  leaveDialog.showModal();
}

async function submitLeave(event) {
  event.preventDefault();
  if (!leavingHorse) {
    return;
  }

  const submitButton = leaveForm.querySelector('[type="submit"]');
  submitButton.disabled = true;
  leaveMessage.textContent = "";
  try {
    await requestJson("/api/horses", {
      method: "POST",
      body: {
        action: "leave",
        index: leavingHorse.index,
        expected_name: leavingHorse.expectedName,
        reason: leaveForm.elements.namedItem("reason").value,
      },
    });
    leaveDialog.close();
    leavingHorse = null;
    const loaded = await loadHorseRecords();
    statusMessage.textContent = loaded ? "Horse moved to left horses." : "";
  } catch (error) {
    leaveMessage.textContent = error instanceof Error
      ? error.message
      : "Could not update the horse record.";
  } finally {
    submitButton.disabled = false;
  }
}

async function startApplication() {
  try {
    const userSession = await requestJson("/api/session");
    if (userSession.authenticated) {
      showApplication(userSession);
    } else {
      showLogin();
    }
  } catch (error) {
    showLogin();
    loginMessage.textContent = error instanceof Error
      ? error.message
      : "Could not connect to the horse records service.";
  }
}

loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!loginForm.reportValidity()) {
    return;
  }

  const username = loginForm.elements.username.value;
  const password = loginForm.elements.password.value;
  const submitButton = loginForm.querySelector('[type="submit"]');
  submitButton.disabled = true;
  loginMessage.textContent = "";
  try {
    const userSession = await requestJson("/api/login", {
      method: "POST",
      csrf: false,
      body: { username, password },
    });
    loginForm.elements.password.value = "";
    showApplication(userSession);
  } catch (error) {
    loginMessage.textContent = error instanceof Error
      ? error.message
      : "Could not sign in.";
  } finally {
    submitButton.disabled = false;
  }
});

document.querySelector("#logout-button").addEventListener("click", async () => {
  try {
    await requestJson("/api/logout", { method: "POST", body: {} });
    showLogin();
  } catch (error) {
    statusMessage.textContent = error instanceof Error
      ? error.message
      : "Could not sign out.";
  }
});

document.querySelector("#refresh-button").addEventListener("click", loadHorseRecords);
document.querySelector("#export-csv-button").addEventListener("click", exportHorseRecords);
importCsvButton.addEventListener("click", openCsvImportDialog);
csvFileInput.addEventListener("change", selectCsvFile);
csvImportForm.addEventListener("submit", importHorseRecords);
document.querySelector("#cancel-csv-import").addEventListener("click", () => {
  csvImportDialog.close();
});
csvImportDialog.addEventListener("close", () => {
  csvFileToImport = null;
  csvFileInput.value = "";
});
document.querySelector("#add-horse-button").addEventListener("click", () => {
  openHorseForm("add");
});
document.querySelector("#edit-horse-button").addEventListener("click", () => {
  const select = document.querySelector("#active-horse-select");
  if (!select) {
    return;
  }
  const index = Number(select.value);
  openHorseForm("update", index, records.available_horses[index]);
});
document.querySelector("#leave-horse-button").addEventListener("click", openLeaveDialog);
document.querySelector("#cancel-horse-form").addEventListener("click", closeHorseForm);
document.querySelector("#cancel-horse-form-footer").addEventListener("click", closeHorseForm);
horseForm.addEventListener("submit", saveHorse);
leaveForm.addEventListener("submit", submitLeave);
document.querySelector("#cancel-leave").addEventListener("click", () => {
  leaveDialog.close();
  leavingHorse = null;
});

overviewTab.addEventListener("click", () => setTab(overviewTab));
activeTab.addEventListener("click", () => setTab(activeTab));
leftTab.addEventListener("click", () => setTab(leftTab));
document.querySelector('[role="tablist"]').addEventListener("keydown", (event) => {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") {
    return;
  }

  event.preventDefault();
  const currentIndex = tabs.indexOf(document.activeElement);
  const direction = event.key === "ArrowRight" ? 1 : -1;
  const nextTab = tabs[(currentIndex + direction + tabs.length) % tabs.length];
  nextTab.focus();
  setTab(nextTab);
});

startApplication();
