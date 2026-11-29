// IndexedDB: drafts (UI snapshot), outgoing message queue and audio captured while offline. Synced on reconnect.
const DB = "JanVaani";
const STORES = ["drafts", "outbox", "audio"] as const;
type Store = (typeof STORES)[number];

function open(): Promise<IDBDatabase> {
  return new Promise((res, rej) => {
    if (typeof indexedDB === "undefined") return rej(new Error("no-indexeddb"));
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => {
      for (const s of STORES) if (!req.result.objectStoreNames.contains(s)) req.result.createObjectStore(s, { autoIncrement: s !== "drafts" });
    };
    req.onsuccess = () => res(req.result);
    req.onerror = () => rej(req.error);
  });
}

async function tx<T>(store: Store, mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open();
  return new Promise((res, rej) => {
    const r = fn(db.transaction(store, mode).objectStore(store));
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  });
}

export const offline = {
  saveDraft: (recordId: string, draft: unknown) => tx("drafts", "readwrite", (s) => s.put(draft, recordId)).catch(() => undefined),
  loadDraft: (recordId: string) => tx<any>("drafts", "readonly", (s) => s.get(recordId)).catch(() => undefined),
  queue: (recordId: string, msg: unknown) => tx("outbox", "readwrite", (s) => s.add({ recordId, msg })).catch(() => undefined),
  saveAudio: (recordId: string, pcm: ArrayBuffer) => tx("audio", "readwrite", (s) => s.add({ recordId, pcm })).catch(() => undefined),
  async drain(store: "outbox" | "audio"): Promise<any[]> {
    try {
      const all = await tx<any[]>(store, "readonly", (s) => s.getAll());
      await tx(store, "readwrite", (s) => s.clear());
      return all;
    } catch { return []; }
  },
};

/** Upload audio captured while offline and return queued WS messages to replay. */
export async function syncOffline(token: string | null): Promise<any[]> {
  const audio = await offline.drain("audio");
  const byRecord = new Map<string, ArrayBuffer[]>();
  for (const a of audio) byRecord.set(a.recordId, [...(byRecord.get(a.recordId) || []), a.pcm]);
  for (const [rid, chunks] of byRecord) {
    const blob = new Blob(chunks);
    await fetch(`/api/records/${rid}/audio`, { method: "POST", body: blob, headers: token ? { Authorization: `Bearer ${token}` } : {} })
      .catch(() => undefined);
  }
  return offline.drain("outbox");
}
