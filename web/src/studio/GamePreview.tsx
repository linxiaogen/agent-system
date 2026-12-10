import { useEffect, useMemo, useRef, useState } from "react";
import frame from "./game-frame.html?raw";

export default function GamePreview({ source }: { source: string }) {
  const iframe = useRef<HTMLIFrameElement>(null);
  const [observed, setObserved] = useState<number | null>(null);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const html = useMemo(() => frame.replace("/* GAME_RULES */", () =>
    source.replace(/<\/script/gi, "<\\/script")), [source]);

  useEffect(() => {
    const timeout = window.setTimeout(() => setFailed(true), 2000);
    const receive = (event: MessageEvent) => {
      if (!iframe.current || event.source !== iframe.current.contentWindow) return;
      if (event.data?.type === "studio:ready") {
        window.clearTimeout(timeout); setReady(true); setFailed(false);
      }
      if (event.data?.type === "studio:observed" && typeof event.data.score === "number")
        setObserved(event.data.score);
    };
    window.addEventListener("message", receive);
    iframe.current?.contentWindow?.postMessage("studio:ping", "*");
    return () => { window.clearTimeout(timeout); window.removeEventListener("message", receive); };
  }, []);

  return <>
    <iframe ref={iframe} title="试玩打砖块" className="studio-frame" sandbox="allow-scripts"
      referrerPolicy="no-referrer" srcDoc={html}
      onLoad={() => iframe.current?.contentWindow?.postMessage("studio:ping", "*")} />
    {failed && !ready && <p role="alert" className="studio-error">此版本预览未能启动，可从下方版本对照返回先前版本。</p>}
    <div className="studio-controls">
      <button disabled={!ready} onClick={() => iframe.current?.contentWindow?.postMessage("studio:collision", "*")}>复现一次碰撞</button>
      <span aria-live="polite" data-result={observed === null ? undefined : observed === 10 ? "pass" : "fail"}>
        {observed === null ? "预期 10 分" : <>本次实测 <strong>{observed} 分</strong> · 预期 10 分</>}
      </span>
    </div>
  </>;
}
