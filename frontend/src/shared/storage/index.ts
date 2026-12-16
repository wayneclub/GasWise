type Store = { name: string; since: number; keyPath?: string }

export const reloadStorage = 'gaswise:storage-reload'

/** Keep migrations in the browser's atomic versionchange transaction. */
export function openDatabase(name: string, version: number, stores: Store[], error: string): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') return reject(new Error(error))
    const request = indexedDB.open(name, version)
    let failed = false
    const notify = () => window.dispatchEvent(new Event(reloadStorage))
    function fail() {
      if (failed) return
      failed = true
      reject(new Error(error))
      notify()
    }
    request.onblocked = request.onerror = fail
    request.onupgradeneeded = ({ oldVersion }) => {
      if (failed) return request.transaction?.abort()
      const db = request.result
      for (const store of stores) {
        if (oldVersion < store.since && store.since <= version && !db.objectStoreNames.contains(store.name)) {
          db.createObjectStore(store.name, store.keyPath ? { keyPath: store.keyPath } : undefined)
        }
      }
    }
    request.onsuccess = () => {
      const db = request.result
      if (failed) return db.close()
      db.onversionchange = () => { db.close(); notify() }
      resolve(db)
    }
  })
}
export * from './persistence'
