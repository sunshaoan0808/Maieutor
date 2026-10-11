import { expect, it } from 'vitest'
import { safeSourceCodeUrl } from './useSourceCodeUrl'

it('only renders source links when the deployment provides an http(s) URL', () => {
  expect(safeSourceCodeUrl('https://github.com/wlohf/Maieutor')).toBe('https://github.com/wlohf/Maieutor')
  expect(safeSourceCodeUrl('http://localhost:8000/source')).toBe('http://localhost:8000/source')
  expect(safeSourceCodeUrl('')).toBeNull()
  expect(safeSourceCodeUrl('javascript:alert(1)')).toBeNull()
  expect(safeSourceCodeUrl('//example.com/repository')).toBeNull()
  expect(safeSourceCodeUrl('/internal')).toBeNull()
})
