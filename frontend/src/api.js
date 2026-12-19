const base = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '') + '/api'
export const needsBackend =
  import.meta.env.PROD && !import.meta.env.VITE_API_URL && window.location.hostname.endsWith('.vercel.app')

function unpack(status, data, path) {
  if (status === 401 && path !== '/auth/me') window.dispatchEvent(new Event('session-ended'))
  if (status < 200 || status >= 300) {
    const detail = Array.isArray(data?.detail) ? data.detail[0]?.msg : data?.detail
    const error = new Error(typeof detail === 'string' ? detail : 'Request failed. Please try again.')
    error.status = status
    throw error
  }
  if (status !== 204 && (!data || typeof data !== 'object')) throw new Error('Unexpected API response.')
  return data
}

export async function api(path, { body, headers, ...options } = {}) {
  if (needsBackend)
    throw new Error('The hosted API is awaiting setup. Accounts and repositories are unavailable here.')
  let response
  try {
    response = await fetch(base + path, {
      credentials: 'include',
      ...options,
      headers: { ...(body && { 'Content-Type': 'application/json' }), ...headers },
      body: body == null ? undefined : JSON.stringify(body),
    })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new Error('Unable to reach CodeMind. Check your connection and try again.')
  }
  return unpack(response.status, await response.json().catch(() => null), path)
}

export function upload(path, data, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', base + path)
    xhr.withCredentials = true
    xhr.responseType = 'json'
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress?.(Math.round((100 * e.loaded) / e.total))
    }
    xhr.onload = () => {
      try {
        resolve(unpack(xhr.status, xhr.response, path))
      } catch (e) {
        reject(e)
      }
    }
    xhr.onerror = () => reject(new Error('Upload failed. Check your connection.'))
    xhr.send(data)
  })
}
