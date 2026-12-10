/** unified diff 的着色：只认 +/- 和 hunk 头，够用了 */
export function DiffView({ diff }: { diff: string }) {
  const lines = diff.split("\n");
  return (
    <pre className="max-h-[360px] overflow-auto rounded-md bg-bg p-2 font-mono text-[12px] leading-[1.5]">
      {lines.map((line, index) => {
        let className = "text-dim";
        if (line.startsWith("+++") || line.startsWith("---")) className = "text-dim";
        else if (line.startsWith("+")) className = "text-ok";
        else if (line.startsWith("-")) className = "text-err";
        else if (line.startsWith("@@")) className = "text-accent";
        return (
          <div key={index} className={className}>
            {line || " "}
          </div>
        );
      })}
    </pre>
  );
}
