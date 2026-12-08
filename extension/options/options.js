// The options page: the profile comes in from a file the owner picks, and stays in this browser's extension storage.
"use strict";

const $ = (id) => document.getElementById(id);

function problemWith(profile) {
  if (!profile || typeof profile !== "object") return "not a profile file";
  if (profile.version !== 1) return `made for another version of the extension (version ${profile.version})`;
  if (!profile.identity || !profile.identity.email || !profile.languages || !Object.keys(profile.languages).length) return "it has no identity or no language";
  if (!profile.files) return "it has no CV file";
  return "";
}

function show(profile) {
  const box = $("profile");
  box.textContent = "";
  $("remove").hidden = !profile;
  if (!profile) {
    const p = document.createElement("p");
    p.className = "soft";
    p.textContent = "No profile imported yet.";
    box.append(p);
    return;
  }
  const answers = Object.keys(profile.personal || {}).length + Object.keys(profile.job || {}).length;
  const rows = [
    ["Name", profile.identity.full_name],
    ["E-mail", profile.identity.email],
    ["Phone", profile.identity.phone],
    ["Languages", Object.keys(profile.languages).map((l) => l.toUpperCase()).join(", ")],
    ["CV files", Object.values(profile.files).map((f) => f.name).join(", ")],
    ["Letters", Object.entries(profile.languages).filter(([, d]) => d.letter).map(([l]) => l.toUpperCase()).join(", ") || "none"],
    ["Your answers", `${answers} given, ${(profile.questions || []).length} question rule(s)`],
    ["Written", String(profile.generated_at || "").replace("T", " ").replace("Z", " UTC")],
  ];
  const list = document.createElement("dl");
  for (const [name, value] of rows) {
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = name;
    dd.textContent = value || "—";
    list.append(dt, dd);
  }
  box.append(list);
}

$("file").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  let profile = null;
  try { profile = JSON.parse(await file.text()); } catch { /* reported below */ }
  const problem = problemWith(profile);
  if (problem) {
    $("message").textContent = `Not imported: ${problem}.`;
  } else {
    await browser.storage.local.set({ profile });
    $("message").textContent = "Imported.";
    show(profile);
  }
  event.target.value = "";
});

$("remove").addEventListener("click", async () => {
  await browser.storage.local.remove("profile");
  $("message").textContent = "Removed from this browser.";
  show(null);
});

browser.storage.local.get("profile").then((stored) => show(stored.profile || null));
