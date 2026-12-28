/**
 * Stands in for the Python API on the public demo site, which can only serve files.
 *
 * Everyone in demo-data.json is invented. With real patients this would be unsafe:
 * the limit of 10 only protects people when the records stay on a server.
 * tests/test_site.py checks that these rules give the same replies as query.py.
 */
const COMPARE = {
  ">": (a, b) => a > b,
  ">=": (a, b) => a >= b,
  "<": (a, b) => a < b,
  "<=": (a, b) => a <= b,
};

export class DemoEngine {
  constructor(data) {
    this.data = data;
    this.released = [new Set(data.patients.keys())];
    this.count(data.research);
  }

  count(query) {
    const group = this.matching(query);
    if (group.size < this.data.minCount) return refuse(this.data.refusedSmall);
    if (this.released.some((earlier) => this.isolates(group, earlier))) return refuse(this.data.refusedCombination);
    this.released.push(group);
    return { status: "answered", count: group.size, message: `${group.size.toLocaleString("en")} patients match.` };
  }

  /** True if the two groups differ by a few people, so comparing them would expose those few. */
  isolates(a, b) {
    let shared = 0;
    for (const person of a) if (b.has(person)) shared++;
    const different = a.size + b.size - 2 * shared;
    return different > 0 && different < this.data.minCount;
  }

  matching({ diagnosis, drug, lab }) {
    const group = new Set();
    this.data.patients.forEach((person, index) => {
      const dose = drug && person.drugs[drug.name];
      if (diagnosis && !person.diagnoses.includes(diagnosis.code)) return;
      if (drug && !dose) return;
      if (drug?.min_age_at_first != null && dose.age < drug.min_age_at_first) return;
      if (lab && !(person.labs[lab.code] ?? []).some(([day, value]) =>
        COMPARE[lab.operator](value, lab.value) && (!lab.after_first_drug || day > dose.day))) return;
      group.add(index);
    });
    return group;
  }
}

const refuse = (message) => ({ status: "refused", count: null, message });

if (typeof window !== "undefined") {
  const load = window.fetch.bind(window);
  const ready = load("demo-data.json")
    .then((response) => response.json())
    .then((data) => ({ data, engine: new DemoEngine(data) }));

  window.fetch = async (url, options) => {
    const { data, engine } = await ready;
    const replies = {
      "/api/options": () => data.options,
      "/api/report": () => data.report,
      "/api/bad-inputs": () => data.badInputs,
      "/api/research-question": () => ({ query: data.research, answer: engine.count(data.research) }),
      "/api/count": () => engine.count(JSON.parse(options.body)),
    };
    return url in replies ? Response.json(replies[url]()) : load(url, options);
  };
}
