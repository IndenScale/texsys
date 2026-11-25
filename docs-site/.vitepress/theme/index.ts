import type { Theme } from "vitepress";
import DefaultTheme from "vitepress/theme";
import "./tokens.css";
import "./custom.css";
import Layout from "./Layout.vue";
import ProductHome from "./components/ProductHome.vue";
import DownloadCenter from "./components/DownloadCenter.vue";
import AnnotatedShot from "./components/AnnotatedShot.vue";
import QuickStartGuide from "./components/QuickStartGuide.vue";
import DocsSubNav from "./components/DocsSubNav.vue";
import SearchGuidance from "./components/SearchGuidance.vue";
import DocCallout from "./components/DocCallout.vue";
import CapabilityGrid from "./components/CapabilityGrid.vue";

export default {
  extends: DefaultTheme,
  Layout,
  enhanceApp({ app }) {
    app.component("ProductHome", ProductHome);
    app.component("DownloadCenter", DownloadCenter);
    app.component("AnnotatedShot", AnnotatedShot);
    app.component("QuickStartGuide", QuickStartGuide);
    app.component("DocsSubNav", DocsSubNav);
    app.component("SearchGuidance", SearchGuidance);
    app.component("DocCallout", DocCallout);
    app.component("CapabilityGrid", CapabilityGrid);
  },
} satisfies Theme;
