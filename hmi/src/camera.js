// 同一设备只采集一次，各面板持有克隆轨道；关闭一方不影响另一方。
const cameras = new Map()
const opening = new Map()

export function cameraError(error) {
  return ({
    NotAllowedError: '摄像头权限未获允许。请在网站权限和系统隐私设置中允许摄像头，然后重试。',
    NotFoundError: '未找到摄像头，请连接设备后刷新设备列表。',
    NotReadableError: '摄像头无法读取，可能正被其他应用占用，请关闭占用后重试。',
    OverconstrainedError: '所选摄像头已不可用，请刷新列表并重新选择。',
    SecurityError: '摄像头受到浏览器安全设置限制，请使用 localhost 或 HTTPS 打开。',
  })[error?.name] || error?.message || '摄像头连接失败，请重试。'
}

export function requireCameraSupport() {
  if (!globalThis.isSecureContext) throw new Error('摄像头需要安全连接，请用 http://localhost:5173 或 HTTPS 打开页面。')
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('当前浏览器不支持摄像头，请使用最新版 Chrome、Edge 或 Safari。')
}

export async function listCameras() {
  requireCameraSupport()
  return (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'videoinput')
}

export async function acquireCamera(deviceId = '') {
  requireCameraSupport()
  let entry = cameras.get(deviceId)
  if (!entry) {
    let pending = opening.get(deviceId)
    if (!pending) {
      pending = navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { width: { ideal: 640 }, height: { ideal: 480 }, ...(deviceId ? { deviceId: { exact: deviceId } } : {}) },
      }).then((stream) => {
        const actualId = stream.getVideoTracks()[0].getSettings().deviceId || deviceId
        let value = cameras.get(actualId)
        if (value) stream.getTracks().forEach((t) => t.stop())
        else value = { stream, refs: 0 }
        cameras.set(deviceId, value)
        cameras.set(actualId, value)
        return value
      }).finally(() => opening.delete(deviceId))
      opening.set(deviceId, pending)
    }
    entry = await pending
  }
  entry.refs++
  const stream = entry.stream.clone()
  let released = false
  return { stream, release() {
    if (released) return
    released = true
    stream.getTracks().forEach((t) => t.stop())
    if (--entry.refs === 0) {
      entry.stream.getTracks().forEach((t) => t.stop())
      for (const [key, value] of cameras) if (value === entry) cameras.delete(key)
    }
  } }
}

export async function cameraFrame(video) {
  if (!video?.videoWidth || video.readyState < 2) return null
  const canvas = document.createElement('canvas')
  const scale = Math.min(1, 640 / video.videoWidth, 480 / video.videoHeight)
  canvas.width = Math.round(video.videoWidth * scale)
  canvas.height = Math.round(video.videoHeight * scale)
  canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height)
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.8))
  if (!blob) throw new Error('无法读取摄像头画面，请重新开启。')
  return blob
}
