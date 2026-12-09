// Run with: node --experimental-vm-modules --test tests/desktop.test.mjs
// Exercise the shipped ESM with an SDK test host, without installing app dependencies.
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import vm from 'node:vm'

const source = await readFile(new URL('../desktop/plugin.js', import.meta.url), 'utf8')

test('read-only page registers once, calls scoped endpoints and renders results and errors', async () => {
  const context = vm.createContext({})
  const contributions = [], queries = [], requests = []
  let result = { data: { motions: [] } }
  const host = { state: { connectionId: 'test-gateway', profile: 'alice' } }
  const bindings = {
    react: { createElement: (type, props, ...children) => ({ type, props, children }) },
    '@hermes/plugin-sdk': { host, ROUTES_AREA: 'routes', SIDEBAR_NAV_AREA: 'sidebar.nav',
      useQuery: options => { queries.push(options); return result }, useValue: x => x },
  }
  const mod = new vm.SourceTextModule(source, { context })
  await mod.link(name => {
    assert.ok(Object.hasOwn(bindings, name), name)
    const values = bindings[name]
    return new vm.SyntheticModule(Object.keys(values), function () {
      for (const [key, value] of Object.entries(values)) this.setExport(key, value)
    }, { context })
  })
  await mod.evaluate()
  const plugin = mod.namespace.default
  assert.equal(plugin.defaultEnabled, false)
  plugin.register({ register: c => contributions.push(c), rest: async (...args) => requests.push(args) })
  assert.deepEqual(contributions.map(c => [c.area, c.data.path]), [['routes', '/agora'], ['sidebar.nav', '/agora']])
  const render = tree => {
    if (tree == null || typeof tree === 'boolean') return ''
    if (Array.isArray(tree)) return Array.from(tree, render).join(' ')
    if (typeof tree === 'string' || typeof tree === 'number') return String(tree)
    if (typeof tree.type === 'function') return render(tree.type(tree.props))
    return render(tree.children)
  }
  const page = () => render(contributions[0].render())
  assert.match(page(), /No motions/)
  assert.equal(queries.length, 2)
  for (const opts of queries) await opts.queryFn()
  assert.deepEqual(requests, [['/motions?status=active&limit=30'], ['/motions?status=closed&limit=30']])
  assert.deepEqual(Array.from(queries[0].queryKey), ['agora', 'test-gateway', 'alice', 'motions', 'active'])
  host.state.profile = 'bob'
  result = { data: { motions: [{ motion_id: 'm1', title: 'Format', decision: 'error', rationale: 'Missing profile', created_tasks: ['t_1'] }] } }
  const text = page()
  for (const required of ['Format', 'Missing profile', 't_1']) assert.ok(text.includes(required))
  assert.ok(queries.at(-1).queryKey.includes('bob'))
  result = { isError: true }
  assert.match(page(), /Cannot read Agora/)
  result = {}
  assert.match(page(), /Loading/)
})
