const $ = (id) => document.getElementById(id);

/** Build an element. Text is always set as text, so data can never become markup. */
function make(tag, text = "", className = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  if (className) element.className = className;
  return element;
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

let researchQuestion;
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

function showAnswer({ status, count, message }) {
  if (status !== "answered") return $("answer").replaceChildren(make("p", message, "refused"));
  const line = make("p", "", "count");
  line.append(make("strong", count.toLocaleString("en")), " patients match");
  $("answer").replaceChildren(line);
}

async function ask(event) {
  event.preventDefault();
  const query = readQuestion();
  if (!Object.keys(query).length) {
    $("answer").replaceChildren(make("p", "Choose a diagnosis, a drug or a lab test first."));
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
    $("answer").replaceChildren(make("p", error.message, "refused"));
  } finally {
    button.disabled = false;
  }
}

/** An old answer must not sit under a changed question. */
function clearAnswer() {
  $("answer").replaceChildren(make("p", "Press Count patients to see the answer."));
}

// -- The report ---------------------------------------------------------------

function row(cells) {
  const line = document.createElement("tr");
  for (const cell of cells) {
    const isNumber = typeof cell === "number";
    line.append(make("td", isNumber ? cell.toLocaleString("en") : cell, isNumber ? "number" : ""));
  }
  return line;
}

const ACTIONS = { rejected: "Rejected", removed: "Removed", changed: "Corrected", flagged: "Kept and noted" };

function showReport({ files, rules }) {
  $("files").replaceChildren(...files.map((f) => row([f.file, f.read, f.kept, f.left_out])));
  $("rules").replaceChildren(...rules.map((r) => {
    const line = row([r.why, r.file, ACTIONS[r.action], r.rows ?? "under 10"]);
    line.lastChild.className = "number";
    return line;
  }));
}

// -- Bad inputs ---------------------------------------------------------------

async function runBadInputs() {
  $("run-bad").disabled = true;
  $("bad-summary").className = "";
  $("bad-summary").textContent = "Running…";
  $("bad-results").replaceChildren();
  try {
    const results = await request("/api/bad-inputs", { method: "POST" });
    const passed = results.filter((r) => r.passed).length;
    $("bad-summary").textContent = `${passed} of ${results.length} handled as expected.`;
    $("bad-results").replaceChildren(...results.map((r) => {
      const item = document.createElement("li");
      item.append(
        make("h3", r.name),
        make("p", r.given, "given"),
        make("p", r.observed),
        make("span", r.passed ? "Handled" : "Not handled", r.passed ? "verdict" : "verdict failed"),
      );
      return item;
    }));
  } catch (error) {
    $("bad-summary").className = "error";
    $("bad-summary").textContent = error.message;
  } finally {
    $("run-bad").disabled = false;
  }
}

// -- Start --------------------------------------------------------------------

$("question").addEventListener("submit", ask);
$("question").addEventListener("input", () => { updateParts(); clearAnswer(); });
$("reset").addEventListener("click", () => { showQuestion(researchQuestion); clearAnswer(); });
$("run-bad").addEventListener("click", runBadInputs);

try {
  const [options, research, report] = await Promise.all(
    ["/api/options", "/api/research-question", "/api/report"].map((url) => request(url)),
  );
  labUnits = new Map(options.labs.map((l) => [l.code, l.unit]));
  fillSelect($("diagnosis"), options.diagnoses.map((d) => ({ value: d.code, label: d.name })));
  fillSelect($("drug"), options.drugs.map((d) => ({ value: d, label: d })));
  fillSelect($("lab"), options.labs.map((l) => ({ value: l.code, label: l.name })));
  researchQuestion = research.query;
  showQuestion(researchQuestion);
  showReport(report);
} catch (error) {
  $("answer").replaceChildren(make("p", error.message, "refused"));
}
