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
    req.onerror = () => rej(req.error ?? new Error("indexeddb-open-failed"));
  });
}

async function tx<T>(store: Store, mode: IDBTransactionMode, fn: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open();
  return new Promise((res, rej) => {
    const r = fn(db.transaction(store, mode).objectStore(store));
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error ?? new Error("indexeddb-request-failed"));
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

/** The server accepts at most 16 MB per upload; parts stay well below it. */
export const AUDIO_PART_BYTES = 8 * 1024 * 1024;

/** Consecutive chunks grouped into parts of at most `limit` bytes (a single larger chunk is a part on its own). */
export function audioParts(chunks: ArrayBuffer[], limit = AUDIO_PART_BYTES): ArrayBuffer[][] {
  const parts: ArrayBuffer[][] = [];
  let cur: ArrayBuffer[] = [];
  let size = 0;
  for (const c of chunks) {
    if (cur.length && size + c.byteLength > limit) { parts.push(cur); cur = []; size = 0; }
    cur.push(c);
    size += c.byteLength;
  }
  if (cur.length) parts.push(cur);
  return parts;
}

/** Upload audio captured while offline and return queued WS messages to replay. A part that fails to upload is
 *  kept on the device for the next sync instead of being dropped. */
export async function syncOffline(token: string | null): Promise<any[]> {
  const audio = await offline.drain("audio");
  const byRecord = new Map<string, ArrayBuffer[]>();
  for (const a of audio) byRecord.set(a.recordId, [...(byRecord.get(a.recordId) || []), a.pcm]);
  for (const [rid, chunks] of byRecord) {
    for (const part of audioParts(chunks)) {
      const ok = await fetch(`/api/records/${rid}/audio`, { method: "POST", body: new Blob(part), headers: token ? { Authorization: `Bearer ${token}` } : {} })
        .then((r) => r.ok || r.status === 413 || r.status === 404 || r.status === 403)  // never retry what the server refuses
        .catch(() => false);
      if (!ok) for (const c of part) await offline.saveAudio(rid, c);
    }
  }
  return offline.drain("outbox");
}
