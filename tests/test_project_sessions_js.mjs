/**
 * JS unit tests for project-related functions in static/js/sessions.js
 *
 * Since sessions.js has heavy dependencies, we extract the pure project functions
 * from the source and test them directly with assert.
 */

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const sessionsPath = path.join(__dirname, '..', 'static', 'js', 'sessions.js');
const src = fs.readFileSync(sessionsPath, 'utf8');

// =========================================================================
// Extract the pure project functions and test them in a minimal sandbox
// =========================================================================

// Build a minimal sandbox with just the project-related code
const projectCode = `
// Mock global state
let _projectsCache = [];
let _projectsCacheReady = false;
let _pendingChat = null;
let currentSessionId = null;
let _sessionNavToken = 0;
const API_BASE = 'http://localhost';

// Mock DOM
const document = {
  getElementById: () => null,
  createElement: () => ({ style: {}, addEventListener: () => {}, classList: { add: () => {}, remove: () => {} } }),
  body: { classList: { contains: () => false } }
};

// Mock fetch
let lastFetchUrl = null;
let lastFetchOpts = null;
let _fetchResponse = null;
async function fetch(url, opts) {
  lastFetchUrl = url;
  lastFetchOpts = opts;
  if (typeof _fetchResponse === 'function') return _fetchResponse(url, opts);
  if (_fetchResponse) return _fetchResponse;
  throw new Error('fetch not configured');
}

// Mock sessionStorage
const sessionStorage = {
  _store: {},
  getItem(k) { return this._store[k] || null; },
  setItem(k, v) { this._store[k] = v; },
  removeItem(k) { delete this._store[k]; }
};

// Mock uiModule
const uiModule = {
  showToast: () => {},
  showError: () => {},
  styledPrompt: () => Promise.resolve(''),
};

// Stub helpers called by project functions
function updateMoveToProjectVisibility() {}
function renderSessionList() {}

// Now include the project functions from sessions.js
${extractProjectFunctions(src)}

// Expose for testing
this._testHelpers = {
  loadProjects, createProject, assignSessionToProject,
  resolveFolderName, isProjectFolder, getProjectIdForFolder,
  createDirectChat,
  getCache: () => _projectsCache,
  setCache: (c) => { _projectsCache = c; },
  getReady: () => _projectsCacheReady,
  setReady: (r) => { _projectsCacheReady = r; },
  getLastFetchUrl: () => lastFetchUrl,
  getLastFetchOpts: () => lastFetchOpts,
  setFetchResponse: (r) => { _fetchResponse = r; },
  resetFetch: () => { lastFetchUrl = null; lastFetchOpts = null; _fetchResponse = null; },
  resetState: () => { _projectsCache = []; _projectsCacheReady = false; _pendingChat = null; currentSessionId = null; sessionStorage._store = {}; },
  getPendingChat: () => _pendingChat,
  getCurrentSessionId: () => currentSessionId,
  getSessionStorage: () => sessionStorage,
};
`;

function extractProjectFunctions(source) {
  // Extract the functions we need from sessions.js
  // These are: loadProjects, createProject, assignSessionToProject,
  //           resolveFolderName, isProjectFolder, getProjectIdForFolder, createDirectChat
  const functions = [];

  // Extract loadProjects
  const lp = extractFunction(source, 'export async function loadProjects');
  if (lp) functions.push(lp.replace('export ', ''));

  // Extract createProject
  const cp = extractFunction(source, 'export async function createProject');
  if (cp) functions.push(cp.replace('export ', ''));

  // Extract assignSessionToProject
  const asp = extractFunction(source, 'export async function assignSessionToProject');
  if (asp) functions.push(asp.replace('export ', ''));

  // Extract resolveFolderName
  const rfn = extractFunction(source, 'function resolveFolderName');
  if (rfn) functions.push(rfn);

  // Extract isProjectFolder
  const ipf = extractFunction(source, 'function isProjectFolder');
  if (ipf) functions.push(ipf);

  // Extract getProjectIdForFolder
  const gpif = extractFunction(source, 'function getProjectIdForFolder');
  if (gpif) functions.push(gpif);

  // Extract createDirectChat
  const cdc = extractFunction(source, 'export function createDirectChat');
  if (cdc) functions.push(cdc.replace('export ', ''));

  return functions.join('\n\n');
}

function extractFunction(source, marker) {
  const start = source.indexOf(marker);
  if (start === -1) return null;

  // Find the opening brace
  const braceStart = source.indexOf('{', start);
  if (braceStart === -1) return null;

  // Count braces to find the matching close
  let depth = 1;
  let i = braceStart + 1;
  while (i < source.length && depth > 0) {
    if (source[i] === '{') depth++;
    else if (source[i] === '}') depth--;
    i++;
  }

  return source.substring(start, i);
}

// =========================================================================
// Run tests
// =========================================================================

const ctx = vm.createContext({ console, window: { _projectsCache: [] } });
vm.runInContext(projectCode, ctx);

const t = ctx._testHelpers;

function okJson(data) {
  return { ok: true, json: () => Promise.resolve(data) };
}

console.log('\n--- Project sessions.js unit tests ---\n');

// --- Sync tests ---
console.log('resolveFolderName:');

t.resetState();
assert.equal(t.resolveFolderName('my-folder'), 'my-folder');
assert.equal(t.resolveFolderName(null), null);
assert.equal(t.resolveFolderName(''), '');
console.log('  non-project passthrough  --- ok');

t.setCache([
  { id: '1', name: 'Alpha Project', slug: 'alpha' },
  { id: '2', name: 'Beta Project', slug: 'beta' },
]);
assert.equal(t.resolveFolderName('project:alpha'), 'Alpha Project');
assert.equal(t.resolveFolderName('project:beta'), 'Beta Project');
console.log('  finds project name  --- ok');

assert.equal(t.resolveFolderName('project:missing'), 'project:missing');
console.log('  returns original if not found  --- ok');

console.log('isProjectFolder:');
assert.equal(t.isProjectFolder('project:alpha'), true);
assert.equal(t.isProjectFolder('project:some-name'), true);
assert.equal(t.isProjectFolder('normal-folder'), false);
assert.equal(!!t.isProjectFolder(null), false);
assert.ok(!t.isProjectFolder(''));
assert.equal(!!t.isProjectFolder(undefined), false);
assert.equal(t.isProjectFolder('projects'), false);
console.log('  correct classification  --- ok');

console.log('getProjectIdForFolder:');
assert.equal(t.getProjectIdForFolder('normal'), null);
assert.equal(t.getProjectIdForFolder(null), null);
assert.equal(t.getProjectIdForFolder(''), null);
t.setCache([
  { id: 'pid1', slug: 'alpha' },
  { id: 'pid2', slug: 'beta' },
]);
assert.equal(t.getProjectIdForFolder('project:alpha'), 'pid1');
assert.equal(t.getProjectIdForFolder('project:beta'), 'pid2');
assert.equal(t.getProjectIdForFolder('project:missing'), null);
console.log('  finds / returns null correctly  --- ok');

// --- Async tests ---
(async () => {
  console.log('loadProjects:');

  t.resetState();
  t.setFetchResponse(okJson([
    { id: '1', name: 'Alpha', slug: 'alpha', description: 'First', session_count: 2 },
    { id: '2', name: 'Beta', slug: 'beta', description: 'Second', session_count: 5 },
  ]));
  await t.loadProjects();
  assert.equal(t.getLastFetchUrl(), 'http://localhost/api/projects/');
  assert.equal(t.getCache().length, 2);
  assert.equal(t.getCache()[0].name, 'Alpha');
  assert.equal(t.getCache()[1].name, 'Beta');
  console.log('  fetches and caches  --- ok');

  t.setReady(true);
  await t.loadProjects();
  assert.equal(t.getLastFetchUrl(), 'http://localhost/api/projects/', 'should not refetch');
  console.log('  skips if cache ready  --- ok');

  console.log('createProject:');

  t.resetState();
  t.setFetchResponse(async () => {
    callNum++;
    if (callNum === 1) return okJson({ id: 'new1', name: 'New', slug: 'new', session_count: 0 });
    return okJson([]);
  });
  const result = await t.createProject('My Project', 'desc');
  assert.equal(result.id, 'new1');
  assert.equal(t.getLastFetchOpts().method, 'POST');
  const body = JSON.parse(t.getLastFetchOpts().body);
  assert.equal(body.name, 'My Project');
  assert.equal(body.description, 'desc');
  console.log('  sends POST with correct payload  --- ok');

  console.log('assignSessionToProject:');

  t.resetFetch();
  t.setFetchResponse(okJson({ ok: true, assigned: 1 }));
  const r = await t.assignSessionToProject('proj-1', 'sess-1');
  assert.equal(r.ok, true);
  assert.ok(t.getLastFetchUrl().includes('/api/projects/proj-1/assign'));
  assert.equal(JSON.parse(t.getLastFetchOpts().body).session_id, 'sess-1');
  assert.equal(t.getLastFetchOpts().headers['Content-Type'], 'application/json');
  console.log('  sends correct assign request  --- ok');

  console.log('\nAll project sessions.js tests passed.\n');
})();
