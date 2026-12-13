import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { setApiSessionUser } from '../../services/sessionScope'
import { clearEvaluationDraft, readEvaluationDraft, saveEvaluationDraft } from './evaluationDraft'
beforeEach(() => { localStorage.clear(); setApiSessionUser(7) })
afterEach(() => { vi.restoreAllMocks(); setApiSessionUser(null) })
it('recovers an unsent draft across reloads and isolates accounts', () => {
  expect(saveEvaluationDraft(3, {output_text:'My answer', rubric:'Accuracy'})).toBe(true)
  expect(readEvaluationDraft(3)?.output_text).toBe('My answer')
  setApiSessionUser(8); expect(readEvaluationDraft(3)).toBeNull()
  setApiSessionUser(7); clearEvaluationDraft(3); expect(readEvaluationDraft(3)).toBeNull()
})
it('recovers the original answer and session after a response was lost', () => {
  localStorage.setItem('mnemox.eval-attempt:7:3', JSON.stringify({done:false,
    body:{task_id:3, output_text:'Original answer', rubric:'Accuracy', study_session_id:9}}))
  expect(readEvaluationDraft(3)).toEqual({output_text:'Original answer', rubric:'Accuracy', study_session_id:9})
})
it('does not report saved when browser storage fails', () => {
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
  expect(saveEvaluationDraft(3, {output_text:'Answer', rubric:'Accuracy'})).toBe(false)
})

it('keeps a draft edited in another tab after the older acknowledgement arrives',()=>{
  localStorage.setItem('mnemox.eval-attempt:7:3',JSON.stringify({id:'older',done:true,
    body:{task_id:3,output_text:'Previous answer',rubric:'Accuracy'}}))
  saveEvaluationDraft(3,{output_text:'New draft',rubric:'Accuracy'})
  clearEvaluationDraft(3,'older')
  expect(readEvaluationDraft(3)?.output_text).toBe('New draft')
})

it('does not clear a newer draft after another tab removes the acknowledged attempt',()=>{
  saveEvaluationDraft(3,{output_text:'New draft',rubric:'Accuracy'})
  clearEvaluationDraft(3,'already-acknowledged')
  expect(readEvaluationDraft(3)?.output_text).toBe('New draft')
})
