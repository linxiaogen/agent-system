import { useState } from "react";

import { DiffView } from "./DiffView";
import type { Block } from "../blocks";

type Artifact = Extract<Block, { kind: "artifact" }>;

interface Props {
  artifacts: Artifact[];
  onClose: () => void;
}

/** 第三栏：这次 run 动过的文件。点开看 diff。 */
export function ArtifactsPane({ artifacts, onClose }: Props) {
  const [openPath, setOpenPath] = useState<string | null>(null);

  return (
    <aside className="flex w-[340px] shrink-0 flex-col border-l border-line">
      <div className="flex items-center gap-2 border-b border-line px-3 py-2 text-[12px] text-dim">
        <span>产物</span>
        <span className="text-text">{artifacts.length}</span>
        <button
          type="button"
          onClick={onClose}
          className="ml-auto rounded border border-line px-1.5 hover:bg-panel2"
          title="收起"
        >
          ✕
        </button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {artifacts.length === 0 && (
          <div className="p-3 text-[12px] text-dim">这个 run 还没写文件。</div>
        )}

        {artifacts.map((artifact) => {
          const open = openPath === artifact.path;
          const added = artifact.diff.split("\n").filter((line) => line.startsWith("+")).length;
          const removed = artifact.diff.split("\n").filter((line) => line.startsWith("-")).length;
          return (
            <div key={artifact.id} className="border-b border-line">
              <button
                type="button"
                onClick={() => setOpenPath(open ? null : artifact.path)}
                className="block w-full px-3 py-2 text-left hover:bg-panel2"
              >
                <div className="truncate font-mono text-[12px] text-text">{artifact.path}</div>
                <div className="mt-0.5 flex gap-2 text-[11px]">
                  <span className="text-dim">{artifact.artifactKind}</span>
                  <span className="text-ok">+{added}</span>
                  <span className="text-err">-{removed}</span>
                </div>
              </button>
              {open && (
                <div className="p-2">
                  <DiffView diff={artifact.diff} />
                </div>
              )}
            </div>
          );
        })}
      </div>
    </aside>
  );
}
