import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";
import "./styles/theme.css";
// 原版皮肤：整段搬自旧 index.html 的 <style>（一字未改，只包了 @layer base）
import "./styles/xiaofan-original.css";
// 工作台补充件（旧版没有的：分支切换/导出层/右面板辅助等）
import "./styles/xiaofan.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
