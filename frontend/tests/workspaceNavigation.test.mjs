import test from 'node:test'
import assert from 'node:assert/strict'
import { readWorkspaceRoute, workspacePath, clearWorkspaceLocation } from '../src/services/workspaceNavigation.js'
const id = 'repo_' + 'a'.repeat(32)
test('dashboard routes', () => { for (const p of ['/', '/projects', '/projects/']) assert.deepEqual(readWorkspaceRoute(p), {repositoryId:null,view:'chat',invalid:false}) })
test('chat route round trip', () => assert.deepEqual(readWorkspaceRoute(workspacePath(id)), {repositoryId:id,view:'chat',invalid:false}))
test('issues route round trip', () => assert.equal(readWorkspaceRoute(workspacePath(id,'issues')).view,'issues'))
test('bare repository defaults to chat', () => assert.equal(readWorkspaceRoute('/projects/'+id).view,'chat'))
test('invalid and traversal paths rejected', () => { for (const p of ['/projects/bad','/projects/'+id+'/bad','/projects/'+id+'/../issues','/projects/%2e%2e','//evil.example']) assert.equal(readWorkspaceRoute(p).invalid,true) })
test('path builder rejects bad ids and views', () => {assert.throws(()=>workspacePath('bad'));assert.throws(()=>workspacePath(id,'other'));assert.equal(workspacePath(null),'/')})
test('logout replaces protected URL', () => {let result;globalThis.window={location:{pathname:workspacePath(id),search:'',hash:''},history:{replaceState(...args){result=args}}};try{clearWorkspaceLocation();assert.deepEqual(result,[null,'','/'])}finally{delete globalThis.window}})
