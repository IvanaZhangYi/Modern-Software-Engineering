import { test } from 'node:test'
import assert from 'node:assert/strict'
import { acquireCamera, cameraError, requireCameraSupport } from '../src/camera.js'

function fakeStream() {
  const track = { readyState: 'live', getSettings: () => ({ deviceId: 'usb-camera' }), stop() { this.readyState = 'ended' } }
  return { getTracks: () => [track], getVideoTracks: () => [track], clone: fakeStream }
}

test('camera capture is shared; closing either consumer preserves the other', async () => {
  globalThis.isSecureContext = true
  let captures = 0
  const original = fakeStream()
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { mediaDevices: {
    getUserMedia: async () => { captures++; return original },
  } } })
  const [driver, passenger] = await Promise.all([acquireCamera(), acquireCamera()])
  assert.equal(captures, 1)
  const explicit = await acquireCamera('usb-camera')
  assert.equal(captures, 1)
  driver.release()
  driver.release()
  assert.equal(passenger.stream.getTracks()[0].readyState, 'live')
  assert.equal(original.getTracks()[0].readyState, 'live')
  passenger.release()
  assert.equal(original.getTracks()[0].readyState, 'live')
  explicit.release()
  assert.equal(original.getTracks()[0].readyState, 'ended')
})

test('failed permission request can be retried', async () => {
  let calls = 0
  navigator.mediaDevices.getUserMedia = async () => {
    if (++calls === 1) throw new DOMException('denied', 'NotAllowedError')
    return fakeStream()
  }
  await assert.rejects(acquireCamera(), { name: 'NotAllowedError' })
  const camera = await acquireCamera()
  camera.release()
  assert.equal(calls, 2)
  assert.match(cameraError({ name: 'NotAllowedError' }), /权限/)
})

test('insecure HTTP fails with an actionable explanation before opening a camera', () => {
  globalThis.isSecureContext = false
  assert.throws(requireCameraSupport, /localhost.*HTTPS/)
  globalThis.isSecureContext = true
})
