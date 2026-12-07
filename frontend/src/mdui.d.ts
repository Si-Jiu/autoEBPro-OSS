import type React from "react";
import "mdui/jsx.zh-cn.d.ts";

type CustomElementProps = React.DetailedHTMLProps<
  React.HTMLAttributes<HTMLElement>,
  HTMLElement
>;

declare global {
  namespace React {
    namespace JSX {
      interface IntrinsicElements {
        "mdui-icon-check-box": CustomElementProps;
        "mdui-icon-check-box-outline-blank": CustomElementProps;
        "mdui-icon-checklist": CustomElementProps;
        "mdui-icon-dark-mode": CustomElementProps;
        "mdui-icon-done-all": CustomElementProps;
        "mdui-icon-error-outline": CustomElementProps;
        "mdui-icon-info": CustomElementProps;
        "mdui-icon-light-mode": CustomElementProps;
        "mdui-icon-lock": CustomElementProps;
        "mdui-icon-login": CustomElementProps;
        "mdui-icon-logout": CustomElementProps;
        "mdui-icon-person": CustomElementProps;
        "mdui-icon-play-arrow": CustomElementProps;
        "mdui-icon-refresh": CustomElementProps;
        "mdui-icon-search": CustomElementProps;
        "mdui-icon-stop": CustomElementProps;
        "mdui-icon-terminal": CustomElementProps;
        "mdui-icon-tune": CustomElementProps;
        "mdui-icon-verified-user": CustomElementProps;
      }
    }
  }
}
