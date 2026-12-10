import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import { create } from 'zustand';
import ts from 'typescript';

const source = readFileSync(new URL('../src/features/outfit-generation/model/favorites.store.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText;

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function setup() {
  const auth = create(() => ({ accessToken: 'account-a' }));
  const writes = [];
  const storage = [];
  const api = {
    getFavoriteIds: async () => ['saved'],
    saveFavorite: async id => { writes.push(['save', id]); },
    removeFavorite: async id => { writes.push(['remove', id]); },
  };
  const exports = {};
  vm.runInNewContext(compiled, { exports, Set, Promise,
    localStorage: { setItem: (key, value) => storage.push([key, value]) },
    require: name => {
      if (name === 'zustand') return { create };
      if (name.includes('auth.store')) return { useAuthStore: auth };
      if (name.includes('presentation.api')) return api;
      throw new Error(`Unexpected dependency ${name}`);
    },
  });
  return { store: exports.useFavoritesStore, auth, api, writes, storage };
}

test('favorites save/remove is shared, idempotent and signals other tabs after success', async () => {
  const { store, writes, storage } = setup();
  await store.getState().load();
  assert.equal(await store.getState().change('new', true), true);
  assert.equal(await store.getState().change('new', true), false);
  assert.equal(store.getState().ids.has('new'), true);
  assert.equal(await store.getState().change('saved', false), true);
  assert.equal(store.getState().ids.has('saved'), false);
  assert.deepEqual(writes, [['save', 'new'], ['remove', 'saved']]);
  assert.equal(storage.length, 2);
});

test('rapid repeated clicks create one request and failures preserve the previous state', async () => {
  const { store, api } = setup();
  await store.getState().load();
  const request = deferred();
  let calls = 0;
  api.removeFavorite = () => { calls += 1; return request.promise; };
  const first = store.getState().change('saved', false);
  assert.equal(store.getState().pending.has('saved'), true);
  assert.equal(await store.getState().change('saved', false), false);
  request.reject(new Error('offline'));
  await assert.rejects(first, /offline/);
  assert.equal(calls, 1);
  assert.equal(store.getState().ids.has('saved'), true);
  assert.equal(store.getState().pending.has('saved'), false);
});

test('a late read cannot revert a successful save', async () => {
  const { store, api } = setup();
  await store.getState().load();
  const read = deferred();
  api.getFavoriteIds = () => read.promise;
  const loading = store.getState().load();
  await store.getState().change('new', true);
  read.resolve(['saved']);
  await loading;
  assert.equal(store.getState().ids.has('new'), true);
});

test('account changes clear favorites and discard writes from the previous account', async () => {
  const { store, api, auth } = setup();
  await store.getState().load();
  const write = deferred();
  api.saveFavorite = () => write.promise;
  const saving = store.getState().change('private-a', true);
  auth.setState({ accessToken: 'account-b' });
  assert.equal(store.getState().ids.size, 0);
  assert.equal(store.getState().ready, false);
  api.getFavoriteIds = async () => ['private-b'];
  await store.getState().load();
  write.resolve();
  assert.equal(await saving, false);
  assert.deepEqual([...store.getState().ids], ['private-b']);
});

test('an initial read failure keeps save disabled until a successful retry', async () => {
  const { store, api } = setup();
  api.getFavoriteIds = async () => { throw new Error('offline'); };
  await store.getState().load();
  assert.equal(store.getState().ready, false);
  assert.equal(store.getState().error, true);
  assert.equal(await store.getState().change('new', true), false);
  api.getFavoriteIds = async () => [];
  await store.getState().load();
  assert.equal(store.getState().ready, true);
  assert.equal(store.getState().error, false);
});

test('a late read or failed write cannot reach a new account', async () => {
  const { store, api, auth } = setup();
  await store.getState().load();
  const read = deferred();
  const write = deferred();
  api.getFavoriteIds = () => read.promise;
  api.saveFavorite = () => write.promise;
  const loading = store.getState().load();
  const saving = store.getState().change('private-a', true);
  auth.setState({ accessToken: 'account-b' });
  api.getFavoriteIds = async () => ['private-b'];
  await store.getState().load();
  read.resolve(['private-a']);
  write.reject(new Error('old account request failed'));
  await loading;
  assert.equal(await saving, false);
  assert.deepEqual([...store.getState().ids], ['private-b']);
  assert.equal(store.getState().error, false);
});
