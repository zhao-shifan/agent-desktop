// 【主题外观弹窗】—— 与旧版 index.html「主题选择器」完全一致
// 三个 tab：🎨 主题动效（10 套原版主题卡，body[data-theme] 换肤）/ 🖼️ 官方壁纸库（wp001..jpg）/
// 📷 我的照片（localStorage aria.myWalls，最多 8 张，管理批量删）
// 额外：背景显示方式（smart/cover/contain）+ 毛玻璃/色调/遮罩滑杆（工作台所需）
import { useEffect, useState } from "react";
import { Dialog, DialogContent } from "../components/ui/dialog";
import { useWorkbench, ThemeAppearance } from "./workbench-store";
import { THEMES } from "./original-data";

const MY_WALL_KEY = "aria.myWalls";
const MY_WALL_MAX = 8;

interface MyWall {
  name: string;
  data: string;
}
const getMyWalls = (): MyWall[] => {
  try {
    return JSON.parse(localStorage.getItem(MY_WALL_KEY) || "[]");
  } catch {
    return [];
  }
};

export function ThemeDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
}) {
  const appearance = useWorkbench((s) => s.appearance);
  const save = useWorkbench((s) => s.saveAppearance);
  const [draft, setDraft] = useState<ThemeAppearance>(appearance);
  const [tab, setTab] = useState<"theme" | "wall" | "mywall">("theme");
  const [themeId, setThemeId] = useState<string>("");
  const [wallVer, setWallVer] = useState("");
  const [wallIds, setWallIds] = useState<number[]>(() =>
    Array.from({ length: 25 }, (_, i) => i + 1),
  );
  const [bgMode, setBgMode] = useState(localStorage.getItem("aria.bgMode") || "cover");
  const [myWalls, setMyWalls] = useState<MyWall[]>(getMyWalls);
  const [manage, setManage] = useState(false);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [hideFailed, setHideFailed] = useState<Set<number>>(new Set());

  // 打开时同步（旧版 openThemes）
  useEffect(() => {
    if (!open) return;
    setDraft(appearance);
    setTab("theme");
    setThemeId(localStorage.getItem("aria.theme") || "");
    if (appearance.wallpaper?.startsWith("data:")) {
      /* 已有自定义背景，主题卡不选中 */
    }
    fetch("/api/wallpapers")
      .then((r) => r.json())
      .then((d) => {
        if (Array.isArray(d.ids) && d.ids.length) setWallIds(d.ids);
      })
      .catch(() => {});
  }, [open, appearance]);

  // 实时生效：主题、背景、显示方式
  useEffect(() => {
    if (!open) return;
    // 旧版 setTheme：body[data-theme]
    if (themeId) document.body.dataset.theme = themeId;
    else delete document.body.dataset.theme;

    const el = document.getElementById("bg-layer");
    if (el) {
      if (draft.wallpaper?.startsWith("preset:")) {
        el.style.backgroundImage = "none";
        el.style.background = draft.wallpaper.slice(7);
        el.style.display = "block";
      } else if (draft.wallpaper?.startsWith("data:")) {
        el.style.background = "";
        el.style.backgroundImage = `url(${draft.wallpaper})`;
        el.style.display = "block";
      } else {
        el.style.display = "none";
      }
      el.style.backgroundSize =
        bgMode === "contain" ? "contain" : bgMode === "cover" ? "cover" : "cover";
      el.style.backgroundRepeat = "no-repeat";
      el.style.backgroundPosition = "center";
      el.style.backgroundAttachment = "fixed";
      el.style.filter = `hue-rotate(${draft.tint}deg)`;
    }
    const scrim = document.getElementById("bg-scrim");
    if (scrim) {
      const show = !!draft.wallpaper;
      scrim.style.display = show ? "block" : "none";
      scrim.style.background = `rgba(13,14,17,${draft.scrimOpacity / 100})`;
    }
    document.documentElement.style.setProperty("--glass-blur", `${draft.blurPx}px`);
  }, [draft, themeId, bgMode, open]);

  const setTheme = (id: string) => {
    setThemeId(id);
    localStorage.setItem("aria.theme", id);
    setDraft({ ...draft, wallpaper: null }); // 切主题清掉自定义背景（旧版同款）
  };

  const applyWallpaper = async (src: string) => {
    try {
      const blob = await (await fetch(src)).blob();
      const data = await new Promise<string>((res) => {
        const r = new FileReader();
        r.onload = () => res(String(r.result));
        r.readAsDataURL(blob);
      });
      setDraft({ ...draft, wallpaper: data });
    } catch {
      /* 图片不存在时忽略 */
    }
  };

  const uploadMyWall = (file: File) => {
    if (myWalls.length >= MY_WALL_MAX) {
      alert(`本机最多存 ${MY_WALL_MAX} 张照片，先删几张吧`);
      return;
    }
    const r = new FileReader();
    r.onload = () => {
      const next = [...myWalls, { name: file.name, data: String(r.result) }];
      setMyWalls(next);
      try {
        localStorage.setItem(MY_WALL_KEY, JSON.stringify(next));
      } catch {
        alert("存储空间不足，建议用「模糊景深」壁纸或换小图");
      }
    };
    r.readAsDataURL(file);
  };

  const deleteSelected = () => {
    const next = myWalls.filter((_, i) => !sel.has(i));
    setMyWalls(next);
    localStorage.setItem(MY_WALL_KEY, JSON.stringify(next));
    setSel(new Set());
  };

  const tabBtn = (id: typeof tab, label: string) => (
    <button className={`tab-btn ${tab === id ? "on" : ""}`} onClick={() => setTab(id)}>
      {label}
    </button>
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-w-[600px]"
        style={{ background: "transparent", border: 0, boxShadow: "none", padding: 0 }}
      >
        <div className="modal" style={{ width: "100%" }}>
          <div className="modal-fixed">
            <div className="modal-head">
              <h3>主题外观</h3>
              <button className="x-close" onClick={() => onOpenChange(false)}>✕</button>
            </div>
          </div>

          <div style={{ display: "flex", gap: 8, margin: "14px 0 14px" }}>
            {tabBtn("theme", "🎨 主题动效")}
            {tabBtn("wall", "🖼️ 官方壁纸库")}
            {tabBtn("mywall", "📷 我的照片")}
          </div>

          {/* ---- 主题动效（旧版 10 套主题卡，原样渲染） ---- */}
          {tab === "theme" && (
            <div>
              <p className="sub">点选即生效并自动保存，动态背景特效随主题变化。也可上传自定义背景图。</p>
              <div className="theme-grid">
                {THEMES.map((t) => (
                  <div
                    key={t.id || "default"}
                    className={`theme-card ${themeId === t.id ? "on" : ""}`}
                    onClick={() => setTheme(t.id)}
                  >
                    <span className="tcheck">✓</span>
                    <div className="tprev" style={{ background: t.prev.bg }}>
                      <i className="tdot" style={{ background: t.prev.glow }} />
                      <div className="tbub b1" style={{ background: t.prev.bub }} />
                      <div className="tbub b2" style={{ background: t.prev.accent, opacity: 0.85 }} />
                      <div
                        className="tbar"
                        style={{
                          background: t.prev.bub2,
                          border: `1px solid ${t.prev.accent}22`,
                        }}
                      />
                    </div>
                    <div className="tname">
                      <span>{t.name}</span>
                      {t.badge && <span className="badge">{t.badge}</span>}
                    </div>
                  </div>
                ))}
              </div>

              <div style={{ display: "flex", gap: 10, marginTop: 16 }}>
                <button
                  className="btn-ghost"
                  style={{ flex: 1 }}
                  onClick={() => document.getElementById("xf-bg-file")?.click()}
                >
                  🖼️ 自定义背景图
                </button>
                <button
                  className="btn-ghost"
                  style={{ flex: 1 }}
                  onClick={() => setDraft({ ...draft, wallpaper: null })}
                >
                  ↺ 恢复默认背景
                </button>
              </div>
              <input
                id="xf-bg-file"
                type="file"
                accept="image/*"
                hidden
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (!f) return;
                  const r = new FileReader();
                  r.onload = () => setDraft({ ...draft, wallpaper: String(r.result) });
                  r.readAsDataURL(f);
                }}
              />

              <div className="field" style={{ marginTop: 12 }}>
                <label>背景显示方式</label>
                <select
                  className="prov-select"
                  value={bgMode}
                  onChange={(e) => {
                    setBgMode(e.target.value);
                    localStorage.setItem("aria.bgMode", e.target.value);
                  }}
                >
                  <option value="smart">智能适配（默认·自动）</option>
                  <option value="cover">铺满裁剪（忽略比例）</option>
                  <option value="contain">居中完整显示（模糊衬底）</option>
                </select>
              </div>

              <div className="field">
                <label>毛玻璃模糊度</label>
                <div className="range-row">
                  <input
                    type="range"
                    min={0}
                    max={30}
                    value={draft.blurPx}
                    onChange={(e) => setDraft({ ...draft, blurPx: Number(e.target.value) })}
                  />
                  <span className="range-val">{draft.blurPx}px</span>
                </div>
              </div>
              <div className="field">
                <label>色调偏移</label>
                <div className="range-row">
                  <input
                    type="range"
                    min={0}
                    max={360}
                    value={draft.tint}
                    onChange={(e) => setDraft({ ...draft, tint: Number(e.target.value) })}
                  />
                  <span className="range-val">{draft.tint}°</span>
                </div>
              </div>
              <div className="field">
                <label>遮罩浓度</label>
                <div className="range-row">
                  <input
                    type="range"
                    min={0}
                    max={90}
                    value={draft.scrimOpacity}
                    onChange={(e) => setDraft({ ...draft, scrimOpacity: Number(e.target.value) })}
                  />
                  <span className="range-val">{draft.scrimOpacity}%</span>
                </div>
              </div>
            </div>
          )}

          {/* ---- 官方壁纸库（wp001..jpg，4 列网格，旧版同款） ---- */}
          {tab === "wall" && (
            <div>
              <p className="sub">
                「权时宪 & 张志安」专属壁纸库 · {wallIds.length} 张 × 3 种风格。点击设为背景。
              </p>
              <div style={{ display: "flex", gap: 8, marginBottom: 12, alignItems: "center", flexWrap: "wrap" }}>
                <span style={{ fontSize: 12, color: "var(--dim)" }}>风格：</span>
                <select
                  className="prov-select"
                  style={{ width: "auto", padding: "8px 32px 8px 12px", fontSize: 12.5 }}
                  value={wallVer}
                  onChange={(e) => setWallVer(e.target.value)}
                >
                  <option value="">清晰原味</option>
                  <option value="-dark">暗化 · 深色主题友好</option>
                  <option value="-blur">模糊景深 · 高级感</option>
                </select>
              </div>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(4,1fr)",
                  gap: 8,
                  maxHeight: "46vh",
                  overflowY: "auto",
                }}
              >
                {wallIds
                  .filter((i) => !hideFailed.has(i))
                  .map((i) => {
                    const src = `${import.meta.env.BASE_URL}wallpapers/wp${String(i).padStart(3, "0")}${wallVer}.jpg`;
                    return (
                      <div
                        key={i}
                        className="wall-thumb"
                        title="点击直接设为背景"
                        style={{ height: 78 }}
                        onClick={() => applyWallpaper(src)}
                      >
                        <img
                          src={src}
                          loading="lazy"
                          alt={`壁纸${i}`}
                          style={{ width: "100%", height: "100%", objectFit: "cover" }}
                          onError={() =>
                            setHideFailed((prev) => new Set(prev).add(i))
                          }
                        />
                      </div>
                    );
                  })}
              </div>
              <p style={{ fontSize: 11, color: "var(--faint)", marginTop: 6 }}>
                自定义照片请在「📷 我的照片」标签页上传和管理，只存本机。
              </p>
            </div>
          )}

          {/* ---- 我的照片（本机 8 张，管理批量删） ---- */}
          {tab === "mywall" && (
            <div>
              <p className="sub" style={{ margin: "0 0 10px" }}>
                📷 我的照片（只存本机，不上传服务器）。点图直接设为背景；点「管理」批量删除。
              </p>
              <div style={{ display: "flex", gap: 8, marginBottom: 10, alignItems: "center" }}>
                <label className="btn-primary" style={{ flex: 1, textAlign: "center", cursor: "pointer" }}>
                  📤 添加照片
                  <input
                    type="file"
                    accept="image/*"
                    hidden
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) uploadMyWall(f);
                    }}
                  />
                </label>
                <button
                  className="btn-ghost"
                  style={{ flex: "0 0 auto", padding: "11px 16px" }}
                  onClick={() => {
                    setManage(!manage);
                    setSel(new Set());
                  }}
                >
                  {manage ? "完成" : "管理"}
                </button>
              </div>
              {manage && myWalls.length > 0 && (
                <div style={{ display: "flex", gap: 8, marginBottom: 10 }}>
                  <button
                    className="btn-ghost"
                    style={{ flex: 1 }}
                    onClick={() =>
                      setSel(sel.size === myWalls.length ? new Set() : new Set(myWalls.map((_, i) => i)))
                    }
                  >
                    全选 / 全不选
                  </button>
                  <button
                    className="btn-primary"
                    style={{ flex: 1, background: "#c0392b" }}
                    onClick={deleteSelected}
                  >
                    🗑 删除所选（{sel.size}）
                  </button>
                </div>
              )}
              {myWalls.length === 0 ? (
                <div
                  style={{
                    textAlign: "center",
                    padding: "26px 10px",
                    color: "var(--faint)",
                    fontSize: 12.5,
                  }}
                >
                  还没有上传过照片
                  <br />
                  点上面「添加照片」，就会出现在这里
                </div>
              ) : (
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(4,1fr)",
                    gap: 8,
                    maxHeight: "46vh",
                    overflowY: "auto",
                  }}
                >
                  {myWalls.map((w, i) => (
                    <div
                      key={i}
                      className="wall-thumb"
                      style={{
                        height: 78,
                        position: "relative",
                        borderColor: sel.has(i) ? "var(--accent)" : undefined,
                      }}
                      onClick={() => {
                        if (manage) {
                          const next = new Set(sel);
                          next.has(i) ? next.delete(i) : next.add(i);
                          setSel(next);
                        } else {
                          setDraft({ ...draft, wallpaper: w.data });
                        }
                      }}
                      title={manage ? "点击选择" : "点击设为背景"}
                    >
                      <img
                        src={w.data}
                        alt={w.name}
                        style={{ width: "100%", height: "100%", objectFit: "cover" }}
                      />
                      {manage && (
                        <span
                          style={{
                            position: "absolute",
                            top: 4,
                            right: 4,
                            width: 18,
                            height: 18,
                            borderRadius: "50%",
                            background: sel.has(i) ? "var(--accent)" : "rgba(0,0,0,.5)",
                            color: "#141210",
                            fontSize: 12,
                            display: "grid",
                            placeItems: "center",
                            fontWeight: 700,
                          }}
                        >
                          {sel.has(i) ? "✓" : ""}
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="modal-actions">
            <button
              className="btn-ghost"
              onClick={() => {
                setDraft(appearance);
                setThemeId(localStorage.getItem("aria.theme") || "");
                onOpenChange(false);
              }}
            >
              还原
            </button>
            <button
              className="btn-primary"
              onClick={() => {
                save(draft);
                onOpenChange(false);
              }}
            >
              保存
            </button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
