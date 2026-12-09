// Optional Hermes 1.0 Desktop/Webapp page. The legacy dashboard stays independent.
import { createElement as h } from 'react'
import { host, ROUTES_AREA, SIDEBAR_NAV_AREA, useQuery, useValue } from '@hermes/plugin-sdk'

function MotionList({ ctx, status, scope }) {
  const query = useQuery({
    queryKey: ['agora', ...scope, 'motions', status],
    queryFn: () => ctx.rest(`/motions?status=${status}&limit=30`),
    refetchInterval: 30000,
    retry: false,
  })
  let content
  if (query.isError) {
    content = h('p', { role: 'alert' }, 'Cannot read Agora. Check that its backend is enabled for this agent.')
  } else if (!query.data) {
    content = h('p', null, 'Loading…')
  } else if (!query.data.motions.length) {
    content = h('p', null, 'No motions.')
  } else {
    content = h('ul', null, query.data.motions.map(m => h('li', { key: m.motion_id },
      h('strong', null, m.title), ' · ', m.decision || m.state,
      h('div', null, [m.project, m.motion_id].filter(Boolean).join(' · ')),
      m.rationale && h('p', null, m.rationale),
      m.created_tasks?.length > 0 && h('div', null, 'Kanban: ', m.created_tasks.join(', ')),
    )))
  }
  return h('section', null, h('h3', null, status === 'active' ? 'In discussion' : 'Closed decisions'), content)
}

function Decisions({ ctx }) {
  const scope = [useValue(host.state.connectionId), useValue(host.state.profile)]
  return h('main', { style: { padding: '1rem', overflow: 'auto', height: '100%' } },
    h('h2', null, 'Agora decisions'),
    h('p', null, 'Read-only · Up to 30 motions per list. Use Kanban to inspect the execution cards.'),
    ...['active', 'closed'].map(status => h(MotionList, { key: status, ctx, scope, status })),
  )
}

export default {
  id: 'agora', name: 'Agora', defaultEnabled: false,
  register(ctx) {
    ctx.register({ id: 'decisions', area: ROUTES_AREA, data: { path: '/agora' },
      render: () => h(Decisions, { ctx }) })
    ctx.register({ id: 'nav', area: SIDEBAR_NAV_AREA,
      data: { path: '/agora', label: 'Agora', codicon: 'organization' } })
  },
}
