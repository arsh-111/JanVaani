import { useEffect, useState } from "react";
import { api, auth } from "../lib/api";
import { t, type Lang } from "../lib/i18n";

/** The filled official form as page images, for phones that cannot show a PDF inside the page (Android Chrome).
 *  Same answers and layout as the PDF: the server renders the PDF's form pages with PyMuPDF. */
export function FormPages({ recordId, version, lang }: { recordId: string; version: number; lang: Lang }) {
  const [pages, setPages] = useState<number[] | null>(null);
  useEffect(() => {
    void api<{ pages: number[] }>(`/api/records/${recordId}/pages`).then((r) => setPages(r.pages)).catch(() => setPages([]));
  }, [recordId]);
  if (!pages) return <p className="p-4 text-sm text-muted">…</p>;
  const token = encodeURIComponent(auth.token || "");
  return (
    <div className="flex flex-col gap-3 overflow-y-auto" data-testid="form-pages">
      {pages.map((p) => (
        <img key={`${p}-${version}`} src={`/api/records/${recordId}/pages/${p}.png?token=${token}&lang=${lang}&v=${version}`}
          alt={t(lang, "pageN", { n: p + 1 })} loading="lazy" className="w-full rounded-xl border-[1.5px] border-line bg-white" />
      ))}
    </div>
  );
}
