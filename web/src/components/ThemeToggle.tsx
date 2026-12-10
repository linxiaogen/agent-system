import { useEffect, useState } from "react";

type Theme = "dark" | "light";

function readTheme(): Theme {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

/**
 * 深色 / 浅色切换。
 *
 * 主题只落在 `<html data-theme>` 上，具体颜色由 CSS 变量决定（见 styles.css），
 * 所以组件里不需要任何条件判断。选择存在 localStorage，首屏由 index.html 里的
 * 内联脚本先应用，避免闪一下再变色。
 */
export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(readTheme);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
  }, [theme]);

  const next: Theme = theme === "dark" ? "light" : "dark";

  return (
    <button
      type="button"
      onClick={() => setTheme(next)}
      title={`切到${next === "light" ? "浅色" : "深色"}`}
      aria-label={`切到${next === "light" ? "浅色" : "深色"}`}
      className="shrink-0 whitespace-nowrap rounded-md border border-line px-2 py-0.5 text-[11.5px] text-dim transition-colors hover:border-dim/40 hover:text-text"
    >
      {theme === "dark" ? "☾" : "☀"}
      <span className="hidden sm:inline"> {theme === "dark" ? "深色" : "浅色"}</span>
    </button>
  );
}
