/** Official Trend Mintt marks (brand/v2), switched by theme: white ink on dark, black ink on light. */
import markDark from "../assets/brand/tm_mark_dark.png";
import markLight from "../assets/brand/tm_mark_light.png";
import lockupDark from "../assets/brand/lockup_dark.png";
import lockupLight from "../assets/brand/lockup_light.png";
import { useUi } from "../state/ui";

export function BrandMark({ width = 44, className = "" }: { width?: number; className?: string }) {
  const theme = useUi((s) => s.theme);
  return <img src={theme === "light" ? markLight : markDark} alt="Trend Mintt" width={width} height={Math.round(width * 161 / 320)} className={`select-none ${className}`} draggable={false} />;
}

export function BrandLockup({ width = 180, className = "" }: { width?: number; className?: string }) {
  const theme = useUi((s) => s.theme);
  return <img src={theme === "light" ? lockupLight : lockupDark} alt="TMI Trend Mintt" width={width} height={Math.round(width * 650 / 960)} className={`select-none ${className}`} draggable={false} />;
}
