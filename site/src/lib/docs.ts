// The docs sidebar: three groups in a fixed order, pages sorted by the order sync-docs.mjs gave them.
import { getCollection, type CollectionEntry } from 'astro:content';

export type DocPage = { href: string; title: string; label: string; group: string; entry: CollectionEntry<'docs'> };
export type DocGroup = { key: string; label: string; pages: DocPage[] };

const GROUPS: [string, string][] = [
	['start', 'start here'],
	['guides', 'guides'],
	['reference', 'reference'],
];

export async function docsNav(): Promise<{ groups: DocGroup[]; flat: DocPage[] }> {
	const entries = await getCollection('docs');
	const groups = GROUPS.map(([key, label]) => ({
		key,
		label,
		pages: entries
			.filter((e) => e.id.startsWith(`${key}/`))
			.sort((a, b) => a.data.sidebar.order - b.data.sidebar.order || a.data.title.localeCompare(b.data.title))
			.map((entry) => ({ href: `/${entry.id}/`, title: entry.data.title, label: entry.data.sidebar.label ?? entry.data.title, group: label, entry })),
	}));
	return { groups, flat: groups.flatMap((g) => g.pages) };
}
