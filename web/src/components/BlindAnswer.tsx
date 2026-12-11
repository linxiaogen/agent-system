import { Markdown } from "./Markdown";

export interface BlindRead {
  id: string;
  path: string;
  kind: string;
  start: number;
  end: number;
  excerpt: string;
}

/** A citation must point into a receipt belonging to this anonymous answer. */
export function BlindAnswer({
  text,
  reads,
}: {
  text: string;
  reads: BlindRead[];
}) {
  const paragraphs = text.split(/\n\s*\n/);
  return paragraphs.map((paragraph, index) => {
    const refs: { label: string; excerpt?: string }[] = [];
    const body = paragraph.replace(
      /【读取:([^】]+)】/g,
      (_whole, value: string) => {
        const [id, ranges] = value.split(":");
        const proof = reads.find((r) => r.id === id);
        for (const range of (ranges || "").split(/[,，]/)) {
          const match = /^L?(\d+)(?:-L?(\d+))?$/.exec(range.trim());
          const start = Number(match?.[1]),
            end = Number(match?.[2] || start);
          if (
            !proof ||
            !match ||
            start < proof.start ||
            end < start ||
            end > proof.end
          ) {
            refs.push({ label: "未匹配的读取引用 · " + value });
            break;
          }
          const excerpt = proof.excerpt
            .split(/\r?\n/)
            .slice(start - proof.start, end - proof.start + 1)
            .join("\n");
          refs.push({
            label:
              proof.path + " · L" + start + (end === start ? "" : "–" + end),
            excerpt,
          });
        }
        return "";
      },
    );
    return (
      <div key={index}>
        <Markdown text={body} />
        {refs.map((ref, i) =>
          ref.excerpt !== undefined ? (
            <details key={i}>
              <summary>{ref.label}</summary>
              <pre>{ref.excerpt}</pre>
            </details>
          ) : (
            <small key={i}>{ref.label}</small>
          ),
        )}
      </div>
    );
  });
}
