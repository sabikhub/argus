import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const guard = new Function(readFileSync(new URL('./sheets/guard.js',import.meta.url),'utf8') + 'return guard;')();

test('runs on every Sheet without employee action', () => {
  const manifest = JSON.parse(readFileSync(new URL('./sheets/manifest.json',import.meta.url)));
  assert.deepEqual(manifest.permissions,['storage']);
  assert.deepEqual(manifest.host_permissions,['https://argus.nexityservices.com/*']);
  assert.deepEqual(manifest.content_scripts,[
    {matches:['https://argus.nexityservices.com/connect-sheets*'], js:['bridge.js']},
    {matches:['https://docs.google.com/spreadsheets/*'], js:['guard.js','auto.js'], run_at:'document_start'}
  ]);
  assert.deepEqual(manifest.background,{service_worker:'worker.js'});
});
test('wrong origin is refused before any listener is attached', () => {
  globalThis.location = new URL('https://example.org/spreadsheets/d/test');
  try { assert.equal(guard({command:'start'}),'Open a Sheet first.'); }
  finally { delete globalThis.location; }
});
