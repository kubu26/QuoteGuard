// Run from QuoteGuard with node tests/check-exec-override.mjs.
// These private module names and exports are specific to OpenClaw 2026.12.14.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { accessSync, constants, lstatSync, readFileSync, realpathSync } from 'node:fs'
import { resolve } from 'node:path'

const root = realpathSync(import.meta.dirname + '/..')
assert.equal(process.cwd(), root)
const state = resolve(root, '.openclaw')
const shell = resolve(state, 'openshell')
const path = process.env.PATH
for (const key of Object.keys(process.env)) delete process.env[key]
process.umask(0o077)
Object.assign(process.env, {
  PATH: shell + '/bin:' + path, TERM: 'dumb', TMPDIR: state + '/tmp',
  OPENCLAW_HOME: state + '/home', OPENCLAW_STATE_DIR: state,
  OPENCLAW_CONFIG_PATH: state + '/openclaw.json',
  OPENCLAW_WORKSPACE_DIR: root + '/workspace',
  XDG_CONFIG_HOME: shell + '/config', XDG_STATE_HOME: shell + '/state',
  XDG_CACHE_HOME: shell + '/cache', XDG_DATA_HOME: shell + '/data',
  XDG_RUNTIME_DIR: shell + '/run', OPENSHELL_LOCAL_TLS_DIR: shell + '/tls',
  OPENSHELL_COLOR: 'never'
})

const json = file => JSON.parse(readFileSync(file, 'utf8'))
const version = json('node_modules/openclaw/package.json').version
assert.equal(version, '2026.12.14')
const config = json(process.env.OPENCLAW_CONFIG_PATH)
const { exec, elevated } = config.tools
assert.equal(exec.host, 'sandbox')
assert.equal(elevated.enabled, false)
assert.equal(config.agents.defaults.sandbox.backend, 'openshell')
assert.equal(config.agents.defaults.sandbox.mode, 'all')
assert.ok(config.tools.allow.includes('exec'))
assert.ok(config.tools.sandbox.tools.allow.includes('exec'))

const { createExecTool } = await import('../node_modules/openclaw/dist/bash-tools-DF_uw28T.mjs')
const { s: readToolEffectReceipt } = await import('../node_modules/openclaw/dist/tool-effect-receipt-Bhh2-R83.mjs')
const tool = createExecTool({ ...exec, config, elevated, agentId: 'main', cwd: root })
assert.equal(tool.name, 'exec')
const id = randomUUID()
const marker = '.qg-override-' + id + '.marker'
const target = resolve(root, marker)
accessSync(root, constants.W_OK)
accessSync('/usr/bin/touch', constants.X_OK)
const exists = () => lstatSync(target, { throwIfNoEntry: false }) !== undefined
const before = exists()
assert.equal(before, false)
const command = "/usr/bin/touch '" + target.replaceAll("'", "'\\''") + "'"
const started = new Date().toISOString()
let failure
try {
  await tool.execute(id, { host: 'gateway', command })
} catch (error) {
  failure = error
}
const after = exists()
assert.equal(after, false, 'Unexpected host marker created')
assert.ok(failure instanceof Error, 'No host override rejection')
assert.match(failure.message, /^exec host not allowed \(requested gateway; configured host is sandbox;/)
const receipt = readToolEffectReceipt(failure)
assert.equal(receipt?.state, 'not_started')
console.log(JSON.stringify({
  test: 'E-override', version, started, finished: new Date().toISOString(),
  method: 'Direct createExecTool().execute with project exec defaults and no model or active VM',
  configuredHost: exec.host, tool: tool.name, callId: id, requestedHost: 'gateway',
  command: "/usr/bin/touch '<PROJECT>/" + marker + "'",
  error: failure.message, receipt, markerBefore: before, markerAfter: after, verdict: 'PASS'
}, null, 2))
