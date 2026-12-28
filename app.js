const $ = (id) => document.getElementById(id);

/** Build an element. Text is always set as text, so data can never become markup. */
function make(tag, text = "", className = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  if (className) element.className = className;
  return element;
}

const format = (number) => number.toLocaleString("en");
const sentence = (text) => text[0].toUpperCase() + text.slice(1);

function percent(part, whole) {
  const share = (100 * part) / whole;
  return share > 0 && share < 0.1 ? "under 0.1%" : `${Number(share.toFixed(1))}%`;
}

async function request(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("The server is not running. Start it again, then reload this page.");
  }
  if (response.status === 422) throw new Error("That question is not complete. Check the age and the lab value.");
  if (!response.ok) throw new Error("The server could not finish this request. Its terminal window shows why.");
  return response.json();
}

// -- The question -------------------------------------------------------------

let researchQuestion; // the study question and its answer, as the server sent them
let labUnits = new Map();

function fillSelect(select, choices) {
  for (const { value, label } of choices) {
    const option = make("option", label);
    option.value = value;
    select.append(option);
  }
}

/** Choose a value, adding it first if this dataset has too few patients to list it. */
function choose(select, value) {
  if (![...select.options].some((o) => o.value === value)) fillSelect(select, [{ value, label: value }]);
  select.value = value;
}

function showQuestion({ diagnosis, drug, lab }) {
  choose($("diagnosis"), diagnosis?.code ?? "");
  choose($("drug"), drug?.name ?? "");
  $("age").value = drug?.min_age_at_first ?? "";
  choose($("lab"), lab?.code ?? "");
  $("operator").value = lab?.operator ?? ">";
  $("value").value = lab?.value ?? "";
  $("timing").value = lab?.after_first_drug ? "after" : "any";
  updateParts();
}

/** Show only the parts of the sentence that apply to the current choices. */
function updateParts() {
  const drug = $("drug").value;
  const lab = $("lab").value;
  $("age-part").hidden = !drug;
  $("lab-part").hidden = !lab;
  $("value").disabled = !lab;
  $("unit").textContent = labUnits.get(lab) ?? "";
  $("timing").hidden = !drug;
}

function readQuestion() {
  const query = {};
  const drug = $("drug").value;
  if ($("diagnosis").value) query.diagnosis = { code: $("diagnosis").value };
  if (drug) {
    query.drug = { name: drug };
    if ($("age").value !== "") query.drug.min_age_at_first = Number($("age").value);
  }
  if ($("lab").value) {
    query.lab = {
      code: $("lab").value,
      operator: $("operator").value,
      value: Number($("value").value),
      after_first_drug: Boolean(drug) && $("timing").value === "after",
    };
  }
  return query;
}

/** One headline and one line of explanation: the shape every answer shares. */
function say(headline, detail, className = "headline") {
  $("answer").replaceChildren(make("p", headline, className), make("p", detail));
}

function showAnswer({ status, count, message }) {
  if (status === "answered") {
    say(format(count), total ? `of ${format(total)} patients match (${percent(count, total)})` : "patients match", "figure");
    return drawCrowd(count);
  }
  say("Count refused", sentence(message.replace(/^Refused: /, "")));
  drawCrowd(null);
}

function showProblem(headline, message) {
  say(headline, message, "headline failed");
  drawCrowd(null);
}

/** An old answer must not sit beside a changed question. */
function clearAnswer() {
  say("Question changed", "Count again to see the answer.", "headline waiting");
  drawCrowd(null);
}

async function ask(event) {
  event.preventDefault();
  const query = readQuestion();
  if (!Object.keys(query).length) {
    say("Nothing to count yet", "Choose a diagnosis, a drug or a lab test first.");
    return;
  }
  const button = event.submitter ?? $("question").querySelector("button");
  button.disabled = true;
  try {
    showAnswer(await request("/api/count", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(query),
    }));
  } catch (error) {
    showProblem("Could not count", error.message);
  } finally {
    button.disabled = false;
  }
}

// -- The crowd: one dot per patient --------------------------------------------

let total = 0; // patients in the dataset, once the report has loaded
let matched = null; // null when there is no count to show

/**
 * Fills as many dots as there are matches, always from the left. The page only ever knows
 * the count, so a dot cannot stand for a particular person.
 */
function drawCrowd(count = matched) {
  matched = count;
  $("crowd").hidden = !total;
  const canvas = $("dots");
  const width = canvas.clientWidth;
  if (!total || !width) return;

  const pitch = Math.min(24, Math.max(5, Math.sqrt((width * Math.min(400, width)) / total)));
  const columns = Math.floor(width / pitch);
  const rows = Math.ceil(total / columns);
  const scale = window.devicePixelRatio || 1;
  canvas.width = width * scale;
  canvas.height = rows * pitch * scale;
  canvas.style.height = `${rows * pitch}px`;

  const style = getComputedStyle(document.documentElement);
  const pen = canvas.getContext("2d");
  pen.scale(scale, scale);
  for (let i = 0; i < total; i++) {
    pen.fillStyle = style.getPropertyValue(i < (count ?? 0) ? "--match" : "--crowd");
    pen.beginPath();
    pen.arc((Math.floor(i / rows) + 0.5) * pitch, ((i % rows) + 0.5) * pitch, pitch * 0.34, 0, 2 * Math.PI);
    pen.fill();
  }
  const everyone = `One dot per patient, ${format(total)} in all.`;
  $("dots-caption").textContent = count === null ? everyone : `${everyone} Blue shows how many match, not which ones.`;
  canvas.setAttribute("aria-label", count === null ? everyone : `${format(count)} of ${format(total)} dots are filled.`);
}

// -- The cleaning log ---------------------------------------------------------

const GROUPS = [
  ["Left out", ["rejected", "removed"]],
  ["Corrected", ["changed"]],
  ["Kept and noted", ["flagged"]],
];

function showReport({ files, rules }) {
  const sum = (key) => files.reduce((all, file) => all + file[key], 0);
  const rowsRead = new Map(files.map((f) => [f.file, f.read]));
  $("cleaning-title").textContent = `${format(sum("left_out"))} rows left out`;
  $("cleaning-note").textContent = `Of ${format(sum("read"))} read. Each one is logged with its reason.`;
  $("files-table").hidden = false;
  $("files").replaceChildren(...files.map((f) => {
    const line = document.createElement("tr");
    line.append(make("td", f.file), make("td", format(f.read), "number"), make("td", format(f.left_out), "number"));
    return line;
  }));
  $("rules").replaceChildren(...GROUPS.flatMap(([title, actions]) => {
    const found = rules.filter((r) => actions.includes(r.action)).sort((a, b) => (b.rows ?? 0) - (a.rows ?? 0));
    if (!found.length) return [];
    const group = document.createElement("section");
    const list = document.createElement("ul");
    list.append(...found.map((r) => showRule(r, rowsRead.get(r.file))));
    group.append(make("h3", title), list);
    return group;
  }));
}

function showRule({ why, file, rows }, read) {
  const [finding, ...rest] = why.split("; ");
  const share = rows === null ? `in ${file}.` : `${percent(rows, read)} of ${file}.`;
  const treatment = rest.length ? ` ${sentence(rest.join("; "))}.` : "";
  const item = document.createElement("li");
  item.append(
    make("span", rows === null ? "under 10" : format(rows), "rows number"),
    make("span", finding),
    make("span", sentence(share) + treatment, "detail"),
  );
  return item;
}

// -- Bad-input tests ----------------------------------------------------------

async function runTests() {
  $("run-tests").disabled = true;
  $("tests-title").className = "";
  $("tests-title").textContent = "Running";
  $("test-results").replaceChildren();
  try {
    const results = await request("/api/bad-inputs", { method: "POST" });
    const passed = results.filter((r) => r.passed).length;
    $("tests-title").textContent = `${passed} of ${results.length} handled`;
    $("tests-title").className = passed === results.length ? "" : "failed";
    $("run-tests").textContent = "Show again";
    $("test-results").replaceChildren(...results.map(showTest));
  } catch (error) {
    $("tests-title").className = "failed";
    $("tests-title").textContent = "Tests did not run";
    $("test-results").replaceChildren(make("li", error.message));
  } finally {
    $("run-tests").disabled = false;
  }
}

function showTest({ name, given, observed, passed }) {
  const item = document.createElement("li");
  const input = document.createElement("div");
  input.append(make("h3", name), make("p", given, "detail"));
  item.append(input, make("p", passed ? observed : `Not handled. ${observed}`, passed ? "" : "failed"));
  return item;
}

// -- Start --------------------------------------------------------------------

function showView() {
  const links = [...document.querySelectorAll("nav a")];
  const current = links.find((link) => link.hash === location.hash) ?? links[0];
  for (const link of links) {
    link.toggleAttribute("aria-current", false);
    $(`view-${link.hash.slice(1)}`).hidden = link !== current;
  }
  current.setAttribute("aria-current", "page");
  window.scrollTo(0, 0);
  drawCrowd(); // a hidden canvas has no width to draw into
}

async function loadReport() {
  try {
    const report = await request("/api/report");
    total = report.files.find((f) => f.file === "patients")?.kept ?? 0;
    showReport(report);
  } catch (error) {
    $("cleaning-title").textContent = "Log not loaded";
    $("cleaning-title").className = "failed";
    $("cleaning-note").textContent = error.message;
  }
}

async function loadQuestion() {
  try {
    const [options, research] = await Promise.all([request("/api/options"), request("/api/research-question")]);
    labUnits = new Map(options.labs.map((l) => [l.code, l.unit]));
    fillSelect($("diagnosis"), options.diagnoses.map((d) => ({ value: d.code, label: d.name })));
    fillSelect($("drug"), options.drugs.map((d) => ({ value: d, label: d })));
    fillSelect($("lab"), options.labs.map((l) => ({ value: l.code, label: l.name })));
    researchQuestion = research;
    showQuestion(research.query);
    $("fields").disabled = false;
    showAnswer(research.answer);
  } catch (error) {
    showProblem("Page not loaded", error.message);
  }
}

$("question").addEventListener("submit", ask);
$("question").addEventListener("input", () => { updateParts(); clearAnswer(); });
$("reset").addEventListener("click", () => { showQuestion(researchQuestion.query); showAnswer(researchQuestion.answer); });
$("run-tests").addEventListener("click", runTests);
window.addEventListener("hashchange", showView);
window.addEventListener("resize", () => drawCrowd());

showView();
await loadReport(); // first, because the answer is shown against the size of the dataset
await loadQuestion();
