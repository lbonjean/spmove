import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import ts from 'typescript';

const source = readFileSync(new URL('../src/library-form.ts',import.meta.url),'utf8');
const compiled = ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ES2022}}).outputText;
const {libraryOptions,volume} = await import('data:text/javascript;base64,'+Buffer.from(compiled).toString('base64'));

test('whole-library defaults, a positive cap and current-only mode produce explicit preview options', () => {
  assert.deepEqual(libraryOptions('history',''),{mode:'history',limit:null});
  assert.deepEqual(libraryOptions('current','10'),{mode:'current',limit:10});
  for (const limit of ['0','-1','1.5','invalid',Number.MAX_SAFE_INTEGER+1]) assert.throws(()=>libraryOptions('history',limit));
  assert.throws(()=>libraryOptions('unexpected',null));
});

test('selected and written bytes are displayed as decimal MB or GB without counting skips', () => {
  assert.equal(volume('0'),'0.00 MB');
  assert.equal(volume('1250000'),'1.25 MB');
  assert.equal(volume('1250000000'),'1.25 GB');
});
