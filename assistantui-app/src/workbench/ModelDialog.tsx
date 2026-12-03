// 【模型接入设置弹窗】—— 与旧版 index.html「接入设置」弹窗完全一致
// 数据：original-data.ts 的 PRESETS（19 家服务商，含订阅子版本 versions）
// 逻辑照 usePreset：选服务商 → 自动填 baseUrl/model → 显示版本 tabs + 三步拿 Key + note；
// Key 按 baseUrl 分地址保存（keyStore），切到哪家显示哪家的 Key。
import { useEffect, useMemo, useState } from "react";
import { Dialog, DialogContent } from "../components/ui/dialog";
import { useWorkbench, ModelAccessConfig } from "./workbench-store";
import { PRESETS, type Preset, type PresetVersion } from "./original-data";

const KEY_STORE_LS = "xf.keyStore.v1";

function loadKeyStore(): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(KEY_STORE_LS) || "{}");
  } catch {
    return {};
  }
}
function saveKeyStore(store: Record<string, string>) {
  localStorage.setItem(KEY_STORE_LS, JSON.stringify(store));
}
const norm = (s: string) => (s || "").trim().replace(/\/+$/, "");
const esc = (s: string) => s;

function presetVersions(p: Preset): PresetVersion[] {
  return p.versions && p.versions.length ? p.versions : [p];
}

export function ModelDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
}) {
  const saved = useWorkbench((s) => s.modelConfig);
  const save = useWorkbench((s) => s.saveModelConfig);

  const [providerIdx, setProviderIdx] = useState<string>("-1");
  const [versionIdx, setVersionIdx] = useState(0);
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("");
  const [providerTip, setProviderTip] = useState("选择后自动填入地址与推荐模型");
  const [showKey, setShowKey] = useState(false);
  const [temperature, setTemperature] = useState(0.7);
  const [reasoning, setReasoning] = useState<ModelAccessConfig["reasoning"]>("auto");
  const [formTip, setFormTip] = useState("");
  const [models, setModels] = useState<string[]>([]);
  const keyStore = useMemo(loadKeyStore, [open]);

  // 打开时：尝试匹配当前配置到某个服务商（旧版 openSettings 的逻辑）
  useEffect(() => {
    if (!open) return;
    const cb = norm(saved.baseUrl);
    let matched = -1;
    let matchedVer = 0;
    if (cb) {
      matched = PRESETS.findIndex((p) =>
        presetVersions(p).some((v) => norm(v.base) === cb),
      );
      if (matched >= 0) {
        matchedVer = Math.max(
          0,
          presetVersions(PRESETS[matched]).findIndex((v) => norm(v.base) === cb),
        );
      }
    }
    setFormTip("");
    setTemperature(saved.temperature ?? 0.7);
    setReasoning(saved.reasoning ?? "auto");
    setProviderIdx(String(matched));
    setBaseUrl(cb);
    setModel(saved.model || "");
    setApiKey(keyStore[cb] || saved.apiKey || "");
    setVersionIdx(matchedVer);
    if (matched < 0) setProviderTip("填任何 OpenAI 兼容平台的地址、Key 和模型名");
  }, [open]);

  const applyVersion = (i: string, vi: number) => {
    if (i === "-2") {
      setProviderIdx("-2");
      setProviderTip("填任何 OpenAI 兼容平台的地址（到 /v1 为止）、Key 和模型名");
      return;
    }
    const idx = parseInt(i, 10);
    if (idx < 0 || idx >= PRESETS.length) {
      setProviderIdx(i);
      return;
    }
    const p = PRESETS[idx];
    const vers = presetVersions(p);
    const v = vers[vi] || vers[0];
    setProviderIdx(i);
    setVersionIdx(vi);
    setBaseUrl(v.base);
    setModel(v.model);
    setApiKey(keyStore[norm(v.base)] || "");
    setProviderTip(v.note || p.note || "已自动填入地址与推荐模型，粘贴 Key 即可");
    setFormTip("");
  };

  const currentPreset = parseInt(providerIdx, 10) >= 0 ? PRESETS[parseInt(providerIdx, 10)] : null;
  const versions = currentPreset ? presetVersions(currentPreset) : [];
  const currentVersion = versions[versionIdx] || versions[0] || null;

  const fetchModels = async () => {
    setFormTip("正在获取模型列表…");
    try {
      const r = await fetch("/api/models", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ baseUrl: norm(baseUrl), apiKey }),
      });
      const d = await r.json();
      const list: string[] = (d.data || d.models || []).map((m: any) => m.id || m);
      if (list.length) {
        setModels(list);
        setFormTip(`获取到 ${list.length} 个模型`);
      } else {
        setFormTip("平台未返回模型列表（可以直接手填模型名）");
      }
    } catch (e: any) {
      setFormTip("获取失败：" + (e?.message ?? e));
    }
  };

  const doSave = async () => {
    if (!norm(baseUrl)) return setFormTip("❗ 请先填写 API 地址（Base URL）");
    if (!apiKey.trim()) return setFormTip("❗ 请先粘贴 API Key，否则对话不会发出请求");
    if (!model.trim()) return setFormTip("❗ 请选择或填写模型名");
    // Key 按地址存档（旧版 keyStore 语义）
    const store = loadKeyStore();
    store[norm(baseUrl)] = apiKey.trim();
    saveKeyStore(store);

    save({
      provider: providerIdx,
      baseUrl: norm(baseUrl),
      apiKey: apiKey.trim(),
      model: model.trim(),
      temperature,
      reasoning,
    });

    // 写对话引擎档案：直连你填的地址与 Key
    const cur = (() => {
      try {
        return JSON.parse(localStorage.getItem("xf.settings.v2") || "{}");
      } catch {
        return {};
      }
    })();
    localStorage.setItem(
      "xf.settings.v2",
      JSON.stringify({
        ...cur,
        profiles: [
          {
            id: "custom",
            label: currentPreset ? currentPreset.name.replace(/[🆓🎓🛠️]/gu, "").trim() : "自定义平台",
            baseUrl: norm(baseUrl),
            apiKey: apiKey.trim(),
            model: model.trim(),
            temperature,
            topP: cur?.profiles?.[0]?.topP ?? 1,
            reasoning,
          },
        ],
        activeProfileId: "custom",
      }),
    );
    try {
      const { useStore } = await import("../store");
      useStore.getState().reloadSettings();
    } catch {
      /* noop */
    }
    onOpenChange(false);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-w-[540px]"
        style={{ background: "transparent", border: 0, boxShadow: "none", padding: 0 }}
      >
        <div className="modal" style={{ width: "100%" }}>
          <div className="modal-fixed">
            <div className="modal-head">
              <h3>接入设置</h3>
              <button className="x-close" onClick={() => onOpenChange(false)}>✕</button>
            </div>
            <p className="sub">
              选择服务商后自动填好地址和模型，你只需粘贴对应的 API Key。配置只保存在本机浏览器，不上传任何服务器。
            </p>
          </div>

          <div className="field">
            <label>🏷️ 服务商</label>
            <select
              className="prov-select"
              value={providerIdx}
              onChange={(e) => applyVersion(e.target.value, 0)}
            >
              <option value="-1">— 选择服务商（自动填地址和模型）—</option>
              {PRESETS.map((p, i) => (
                <option key={i} value={String(i)}>
                  {esc(p.name)}
                </option>
              ))}
              <option value="-2">自定义 / 其他 OpenAI 兼容平台</option>
            </select>
            <div className="tip">{providerTip}</div>
          </div>

          {/* 版本 tabs + 三步拿 Key（旧版 steps-box，结构与文案一致） */}
          {currentPreset && (versions.length > 1 || currentVersion?.steps || currentVersion?.url) && (
            <div className="steps-box">
              {versions.length > 1 && (
                <div className="ver-tabs">
                  {versions.map((x, k) => (
                    <button
                      key={k}
                      className={`ver-tab ${k === versionIdx ? "on" : ""}`}
                      onClick={() => applyVersion(providerIdx, k)}
                    >
                      {esc(x.name)}
                    </button>
                  ))}
                </div>
              )}
              {(currentVersion?.url || currentPreset.url) && (currentVersion?.steps || currentPreset.steps) && (
                <>
                  <div className="steps-title">🔑 三步拿到 Key（约 1 分钟）</div>
                  <ol>
                    {(currentVersion?.steps || currentPreset.steps || []).map((s, i) => (
                      <li key={i}>{esc(s)}</li>
                    ))}
                  </ol>
                  <a
                    className="btn-key"
                    href={currentVersion?.url || currentPreset.url}
                    target="_blank"
                    rel="noopener"
                  >
                    🔗 前往官网创建 Key ↗
                  </a>
                </>
              )}
            </div>
          )}

          <div className="field">
            <label>API 地址（Base URL）</label>
            <input
              value={baseUrl}
              placeholder="https://api.deepseek.com/v1"
              onChange={(e) => setBaseUrl(e.target.value)}
            />
          </div>

          <div className="field" style={{ position: "relative" }}>
            <label>API Key</label>
            <input
              type={showKey ? "text" : "password"}
              value={apiKey}
              placeholder="粘贴你在这家平台的 Key"
              onChange={(e) => setApiKey(e.target.value)}
            />
            <button className="key-eye" type="button" onClick={() => setShowKey(!showKey)} title="显示/隐藏">
              {showKey ? "🙈" : "🔑"}
            </button>
          </div>

          <div className="field">
            <label>模型</label>
            <input
              value={model}
              placeholder="如 glm-4-flash"
              autoComplete="off"
              list="xf-model-list"
              onChange={(e) => setModel(e.target.value)}
            />
            <datalist id="xf-model-list">
              {models.map((m) => (
                <option key={m} value={m} />
              ))}
            </datalist>
            <div className="tip">自动填了推荐模型，可手动改；点下方「获取模型列表」可带出全部</div>
          </div>

          <div className="grid2">
            <div className="field">
              <label>创造力</label>
              <select
                className="prov-select"
                value={String(temperature)}
                onChange={(e) => setTemperature(Number(e.target.value))}
              >
                <option value="0">0 · 精确</option>
                <option value="0.7">0.7 · 平衡</option>
                <option value="1">1 · 发散</option>
              </select>
            </div>
            <div className="field">
              <label>推理深度</label>
              <select
                className="prov-select"
                value={reasoning}
                onChange={(e) => setReasoning(e.target.value as any)}
              >
                <option value="auto">跟随模型</option>
                <option value="off">关闭思考</option>
                <option value="low">低</option>
                <option value="medium">中</option>
                <option value="high">高</option>
              </select>
            </div>
          </div>

          <div className="modal-actions">
            <button className="btn-ghost" onClick={fetchModels}>
              获取模型列表
            </button>
            <button
              className="btn-ghost"
              style={{ color: "#e5735f" }}
              onClick={() => {
                const store = loadKeyStore();
                delete store[norm(baseUrl)];
                saveKeyStore(store);
                setApiKey("");
                setFormTip("已清空当前地址的 Key");
              }}
            >
              清空当前 Key
            </button>
            <button className="btn-primary" onClick={doSave}>
              保存并使用
            </button>
          </div>
          <p style={{ fontSize: 12, color: "#e5735f", marginTop: 12, minHeight: 16, textAlign: "center" }}>
            {formTip}
          </p>
        </div>
      </DialogContent>
    </Dialog>
  );
}
