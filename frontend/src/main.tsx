import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import "mdui/mdui.css";
import "mdui/components/button.js";
import "mdui/components/button-icon.js";
import "mdui/components/card.js";
import "mdui/components/checkbox.js";
import "mdui/components/chip.js";
import "mdui/components/divider.js";
import "mdui/components/linear-progress.js";
import "mdui/components/menu-item.js";
import "mdui/components/segmented-button.js";
import "mdui/components/segmented-button-group.js";
import "mdui/components/select.js";
import "mdui/components/tab.js";
import "mdui/components/tabs.js";
import "mdui/components/text-field.js";
import "mdui/components/tooltip.js";
import "mdui/components/top-app-bar.js";
import "mdui/components/top-app-bar-title.js";

import "@mdui/icons/check-box.js";
import "@mdui/icons/check-box-outline-blank.js";
import "@mdui/icons/checklist.js";
import "@mdui/icons/dark-mode.js";
import "@mdui/icons/done-all.js";
import "@mdui/icons/error-outline.js";
import "@mdui/icons/info.js";
import "@mdui/icons/light-mode.js";
import "@mdui/icons/lock.js";
import "@mdui/icons/login.js";
import "@mdui/icons/logout.js";
import "@mdui/icons/person.js";
import "@mdui/icons/play-arrow.js";
import "@mdui/icons/refresh.js";
import "@mdui/icons/search.js";
import "@mdui/icons/stop.js";
import "@mdui/icons/terminal.js";
import "@mdui/icons/tune.js";
import "@mdui/icons/verified-user.js";

import { setColorScheme } from "mdui/functions/setColorScheme.js";
import "./index.css";
import { App } from "./App";

setColorScheme("#3949ab");

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
