import { createContentLoader, type DefaultTheme } from "vitepress";

export async function sidebar(): Promise<DefaultTheme.SidebarItem[]> {
  const pages = await createContentLoader(["*.md", "[0-9]*/**/*.md"]).load();
  const items: DefaultTheme.SidebarItem[] = [];
  const groups = new Map<string, DefaultTheme.SidebarItem>();
  groups.set("/", { items });

  // VitePress gives index.md a trailing slash, so it sorts before its children.
  pages.sort((a, b) => a.url.localeCompare(b.url, "en", { numeric: true }));
  for (const { url, frontmatter } of pages) {
    if (url === "/") continue;
    const text = frontmatter.title;
    if (typeof text !== "string" || !text.trim()) {
      throw new Error(`Missing sidebar title in ${url}`);
    }

    const path = url.replace(/\/$/, "");
    const parent = path.slice(0, path.lastIndexOf("/") + 1);
    const group = groups.get(parent);
    if (!group) throw new Error(`Missing ${parent}index.md for ${url}`);

    const link = url.endsWith("/")
      ? url + "index.md"
      : url.replace(/\.html$/, "");
    const item = { text, link };
    (group.items ??= []).push(item);
    if (url.endsWith("/")) groups.set(url, item);
  }
  return items;
}
