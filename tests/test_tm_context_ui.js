"use strict";
const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const src = fs.readFileSync(path.join(__dirname, "../frontend/app.js"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "../frontend/index.html"), "utf8");
const controls = Array.from(html.matchAll(/id="(tm[^"]+)"/g), m => m[1]);

function harness() {
  function element() {
    return {
      dataset: {}, value: "", options: [], listeners: {}, disabled: false, children: [],
      replaceChildren(...options) { this.options = options; this.children = options; this.textContent = ""; },
      appendChild(child) { this.children.push(child); },
      addEventListener(event, fn) { this.listeners[event] = fn; },
      get selectedOptions() { return this.options.filter(o => o.selected); },
      setCustomValidity(message) { this.error = message; },
      reportValidity() {},
    };
  }
  const elements = Object.fromEntries(controls.map(id => [id, element()]));
  const state = {project: {id: "film-a", genre: "tien_hiep", genre_tags: ["vo_hiep"], cues: [
    {id: "a1", speaker: "Sư tôn", listener: "Đệ tử", source_text: "你来了", translated_text: "Ngươi đến rồi"},
    {id: "a2", source_text: "你看见什么"},
    {id: "a3", scene_genre: "cung_dau"},
  ]}, selectedCueId: "a1"};
  const calls = [], toasts = [];
  let saveCount = 0;
  const context = vm.createContext({
    state, window: {cinePrepareClose: async () => calls.push({flush: true})},
    document: {createElement: element}, el: id => elements[id],
    showToast: text => toasts.push(text), scheduleSaveProject: () => saveCount++,
    pushUndoSnapshot() {}, renderCueList() {}, renderTimeline() {},
    async fetch(url, options = {}) {
      calls.push({url, method: options.method || "GET", body: options.body && JSON.parse(options.body)});
      return {ok: true, json: async () => ({saved: 1, revision: "revision-v1", terms: [{zh: "仙门", vi: "Tiên Môn"}],
        conflicts: Array.from({length: 35}, () => ({
          genre:"cung_dau", speaker:"Đại thần", listener:"Hoàng đế",
          source_text:"<b>tag</b>", current:"Bệ hạ", alternative:"Nhà vua",
        })),
      })};
    },
  });
  const start = src.indexOf("const TM_GENRES = ");
  const end = src.indexOf("async function initApp()", start);
  vm.runInContext(src.slice(start,end), context);
  return {context, state, calls, toasts, elements, get saveCount() { return saveCount; }};
}

test("range applies scene preset to only the selected rows and removes overrides", () => {
  const {context, state, elements, ...r} = harness();
  context.setupTmContext();
  assert.ok(elements.tmPrimaryGenre.options.some(o => o.value === "auto"));
  assert.ok(elements.tmSceneGenre.options.some(o => o.value === "khoa_hoc_vien_tuong"));
  assert.equal(elements.tmPrimaryGenre.value, "tien_hiep");
  elements.tmSceneFirst.value = "1";
  elements.tmSceneLast.value = "2";
  elements.tmSceneGenre.value = "hien_dai";
  elements.tmApplyScene.listeners.click();
  assert.deepEqual(state.project.cues.map(c => c.scene_genre), ["hien_dai", "hien_dai", "cung_dau"]);
  elements.tmSceneFirst.value = "1";
  elements.tmSceneLast.value = "1";
  elements.tmSceneGenre.value = "";
  elements.tmApplyScene.listeners.click();
  assert.deepEqual(state.project.cues.map(c => c.scene_genre), [undefined, "hien_dai", "cung_dau"]);
  assert.equal(context.tmApplyGenreRange(state.project.cues, 0, 2, "vo_hiep"), 0);
});

test("role and genre edits and explicit approval carry project and cue identity", async () => {
  const {context,state,calls,elements} = harness();
  context.setupTmContext();
  elements.tmPrimaryGenre.listeners.change({target: {value: "trinh_tham"}});
  assert.equal(state.project.genre, "trinh_tham");
  elements.tmCueListener.listeners.change({target: {value: " Khách "}});
  assert.equal(state.project.cues[0].listener, "Khách");
  await elements.tmApproveCue.listeners.click();
  const approval = calls.find(c => c.url === "/api/knowledge/save-cue");
  assert.ok(calls[calls.indexOf(approval)-1].flush);
  assert.equal(approval.body.project_id, "film-a");
  assert.equal(approval.body.cue_id, "a1");
  assert.equal(approval.body.listener, "Khách");
  assert.equal(approval.body.translated_text, "Ngươi đến rồi");
});

test("series terms use a separate GET/PUT, not project autosave", async () => {
  const h = harness();
  h.context.setupTmContext();
  await h.context.loadTmTerms(h.state.project.id);
  assert.equal(h.elements.tmLockedTerms.value, "仙门=Tiên Môn");
  h.elements.tmLockedTerms.value = "師尊=Sư tôn\n仙门=Tiên Môn";
  await h.elements.tmSaveTerms.listeners.click();
  assert.equal(h.saveCount, 0);
  assert.deepEqual(h.calls.at(-1), {
    url: "/api/projects/film-a/tm-terms", method: "PUT",
    body: {revision: "revision-v1", terms: [{zh: "師尊", vi: "Sư tôn", kind: "term"}, {zh: "仙门", vi: "Tiên Môn", kind: "term"}]},
  });
  assert.equal(h.context.tmParseTerms("missing equals"), null);
});


test("conflicts view is read-only, bounded and displays literal text", async () => {
  const h=harness();
  h.context.setupTmContext();
  await h.elements.tmViewConflicts.listeners.click();
  assert.equal(h.calls.at(-1).url, "/api/projects/film-a/tm-conflicts");
  assert.equal(h.calls.at(-1).method, "GET");
  const children=h.elements.tmConflictResults.children;
  assert.equal(children.length,31);
  assert.equal(children[1].children[1].textContent, "<b>tag</b>");
  assert.match(children[1].children[2].textContent, /Bệ hạ/);
  assert.match(children[1].children[3].textContent, /Nhà vua/);
  assert.equal(h.saveCount,0);
});

test("changing the series ID on the same project reloads the terms and clears old conflicts", async () => {
  const h = harness();
  h.context.setupTmContext();
  await new Promise(resolve => setImmediate(resolve));
  h.elements.tmConflictResults.appendChild({textContent:"old series conflict"});
  h.state.project.name_scope = "another-series";
  h.context.syncTmProjectUI();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.calls.filter(c => c.url === "/api/projects/film-a/tm-terms" && c.method === "GET").length, 2);
  assert.equal(h.elements.tmConflictResults.children.length, 0);
});
