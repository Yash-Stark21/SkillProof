import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import CoverageBanner from '../src/components/CoverageBanner.vue'
import EvidenceList from '../src/components/EvidenceList.vue'

describe('CoverageBanner', () => {
  it('explains detector-integrity coverage limits without asserting absence', () => {
    const wrapper = mount(CoverageBanner, {
      props: {
        coverage: {
          state: 'partial',
          reasons: ['eligible_python_ast_parse_failed', 'evidence_item_limit_reached'],
          files_discovered: 4,
          files_inspected: 4,
          files_skipped_by_policy: 0,
        },
      },
    })

    expect(wrapper.text()).toContain('eligible Python file could not be parsed')
    expect(wrapper.text()).toContain('bounded evidence-item limit')
    expect(wrapper.text()).toContain('Unobserved skills are not labeled missing')
  })

  it('keeps an unknown API enum visible without treating it as complete', () => {
    const wrapper = mount(CoverageBanner, {
      props: {
        coverage: {
          state: 'future_state',
          reasons: [],
          files_discovered: 4,
          files_inspected: 2,
          files_skipped_by_policy: 1,
        },
      },
    })

    expect(wrapper.text()).toContain('Unknown coverage')
    expect(wrapper.text()).toContain('future_state')
    expect(wrapper.text()).toContain('will not infer what that state means')
    expect(wrapper.text()).not.toContain('Every eligible file')
  })
})

describe('EvidenceList', () => {
  it('does not assert absence when the coverage enum is unknown', () => {
    const wrapper = mount(EvidenceList, {
      props: {
        evidence: [],
        coverageState: 'future_state',
      },
    })

    expect(wrapper.text()).toContain('Coverage is not confirmed complete')
    expect(wrapper.text()).not.toContain('No detector evidence was found')
  })
})
