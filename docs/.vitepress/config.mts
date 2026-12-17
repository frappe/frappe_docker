import { defineConfig } from "vitepress";
import { sidebar } from "./sidebar.mts";

// https://vitepress.dev/reference/site-config
export default defineConfig({
  title: "Frappe Docker Docs",
  description: "Frappe in a Container",
  base: "/frappe_docker/",
  head: [["link", { rel: "icon", href: "/frappe_docker/favicon.png" }]],
  markdown: {
    config(md) {
      const fence = md.renderer.rules.fence!;
      md.renderer.rules.fence = (tokens, index, options, env, self) => {
        const token = tokens[index];
        if (["mermaid", "mmd"].includes(token.info.trim())) {
          return `<ClientOnly><PeleDiagram source="${encodeURIComponent(token.content)}" /></ClientOnly>`;
        }
        return fence(tokens, index, options, env, self);
      };
    },
  },
  themeConfig: {
    logo: "/frappe-docker.png",
    // https://vitepress.dev/reference/default-theme-config
    nav: [{ text: "Home", link: "/" }],

    socialLinks: [
      { icon: "github", link: "https://github.com/frappe/frappe_docker/" },
    ],
    search: {
      provider: "local",
    },
  },
  vite: {
    plugins: [
      {
        name: "docs-sidebar",
        // The content loader needs VitePress to finish resolving the site first.
        async configResolved({ vitepress }) {
          if (vitepress) vitepress.site.themeConfig.sidebar = await sidebar();
        },
        async hotUpdate({ file, type, server }) {
          if (
            this.environment.name === "client" &&
            type !== "update" &&
            file.endsWith(".md")
          ) {
            await server.restart();
          }
        },
      },
    ],
  },
});
