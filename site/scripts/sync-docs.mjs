// Builds the docs pages from the repository's own text, so the site never drifts from it:
// each `## ` section of README.md becomes a page, and each plugin/references/*.md a reference page.
// The pages are generated (git-ignored); edit the README or the reference, not the page.
import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const site = join(dirname(fileURLToPath(import.meta.url)), '..');
const repo = join(site, '..');
const docs = join(site, 'src/content/docs');
const blob = 'https://github.com/alviinaditya/trust-harness/blob/main/';
const edit = 'https://github.com/alviinaditya/trust-harness/edit/main/';

// README section title -> [folder, slug, sidebar order]. A section missing here still gets a guide page.
const sections = {
	'Install': ['start', 'install', 1],
	'Workflow': ['start', 'workflow', 2],
	'What it answers': ['start', 'what-it-answers', 3],
	'Per-project files': ['guides', 'project-files', 1],
	'Extending: add a step': ['guides', 'add-a-step', 2],
	'Multi-repo workspaces': ['guides', 'workspaces', 3],
	'Stronger evidence: property tests and formal verification': ['guides', 'stronger-evidence', 4],
	'Token and time economy': ['guides', 'token-and-time', 5],
	'Layout': ['guides', 'contributing', 9],
	'Development': ['guides', 'contributing', 9],
};
// Sidebar labels for titles too long for one line in the sidebar; the page keeps its full title.
const labels = {
	'Stronger evidence: property tests and formal verification': 'Stronger evidence',
	'Reports and the findings ledger': 'Reports and findings',
};
const references = {
	'config.md': ['Configuration', 1],
	'spec-template.md': ['Spec format', 2],
	'report-format.md': ['Reports and the findings ledger', 3],
	'rubric.md': ['Review rubric', 4],
	'workspace.md': ['Workspace mode', 5],
};

const slugify = (text) => text.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');

const esc = (text) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const PATH = /^[\w.@<>{},*-]+(?:\/[\w.@<>{},*-]*)*$/;
const icon = {
	dir: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
	file: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>',
};

// A plain block whose every line is "/trust-harness:<cmd> [args]   what it does" becomes a command list.
function commandList(lines) {
	const rows = lines.map((l) => l.match(/^(\/trust-harness:\S+)((?: \S+)*?)\s{2,}(\S.*)$/));
	if (rows.some((r) => !r)) return null;
	const html = rows.map(([, cmd, args, what]) =>
		`<div class="cmd-row"><button type="button" class="cmd" data-copy="${esc(cmd)}"><code>${esc(cmd)}<span class="cmd-args">${esc(args)}</span></code><span class="cmd-hint">copy</span></button><span class="cmd-what">${esc(what)}</span></div>`);
	return `<div class="cmds">${html.join('')}</div>`;
}

// A plain block that lists paths, indented two spaces per level with an optional note after 3+ spaces, becomes a
// folder tree. Paths are split into folders and merged, so `.harness/specs/  reports/` shows one .harness/ holding both.
function folderTree(lines) {
	const root = { kids: new Map() };
	const stack = [root];
	let parsed = 0;
	for (const line of lines) {
		const m = line.match(/^( *)(\S.*?)(?: {3,}(\S.*))?$/);
		if (!m || m[1].length % 2) return null;
		const depth = m[1].length / 2;
		const names = m[2].split(/ {2,}/);
		if (!names.every((n) => PATH.test(n)) || depth > stack.length - 1) return null;
		const parts = m[3]?.split(/;\s*/) ?? [];
		const notes = names.length > 1 && parts.length === names.length ? parts : [m[3]];
		let base = stack[depth];
		let primary = null;
		names.forEach((name, i) => {
			const segs = name.replace(/\/$/, '').split('/');
			let node = i === 0 ? base : (primary?.parent ?? base);
			segs.forEach((seg, j) => {
				const last = j === segs.length - 1;
				const dir = !last || name.endsWith('/');
				if (!node.kids.has(seg)) node.kids.set(seg, { name: seg, dir, kids: new Map(), parent: node });
				node = node.kids.get(seg);
				node.dir ||= dir;
			});
			if (notes[i]) node.note = notes[i];
			if (i === 0) primary = node;
		});
		stack.length = depth + 1;
		stack.push(primary);
		parsed++;
	}
	const rows = [];
	const walk = (node, depth) => node.kids.forEach((kid) => { rows.push({ depth, ...kid }); walk(kid, depth + 1); });
	walk(root, 0);
	if (!parsed || !rows.some((r) => r.depth > 0) || !rows.some((r) => r.dir)) return null;
	const html = rows.map(({ depth, name, dir, note }) =>
		`<div class="ft-row" style="--d:${depth}"><span class="ft-names"><span class="ft-item ${dir ? 'dir' : 'file'}">${icon[dir ? 'dir' : 'file']}${esc(name)}${dir ? '/' : ''}</span></span>${note ? `<span class="ft-note">${esc(note)}</span>` : '<span></span>'}</div>`);
	return `<div class="ftree"><div class="ft-head"><span class="ft-dots"><i></i><i></i><i></i></span><span>files</span></div><div class="ft-body">${html.join('')}</div></div>`;
}

// Inline markdown the cards need: code spans, links, bold.
const inline = (text) =>
	esc(text)
		.replace(/`([^`]+)`/g, '<code>$1</code>')
		.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
		.replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2">$1</a>');

// A "Question | How it is checked" table becomes a question list, read top to bottom, each marked with who decides it:
// a script (harness.py) or a model (a subagent or the rubric).
function questionCards(table) {
	const rows = table.trim().split('\n').map((l) => l.replace(/^\||\|$/g, '').split('|').map((c) => c.trim()));
	if (rows.length < 3 || rows[0][0] !== 'Question' || rows[0].length !== 2) return null;
	const cards = rows.slice(2).map(([q, how], i) => {
		const by = [/harness\.py/.test(how) && 'script', /subagent|rubric/.test(how) && 'model'].filter(Boolean);
		const tags = by.map((b) => `<span class="qa-by ${b}">${b}</span>`).join('');
		return `<div class="qa"><span class="qa-n">${String(i + 1).padStart(2, '0')}</span><div class="qa-body"><p class="qa-q">${inline(q)}</p><p class="qa-a">${inline(how)}</p></div><span class="qa-tags">${tags}</span></div>`;
	});
	return `<div class="qa-list">${cards.join('')}</div>`;
}

// Tables go in a box that scrolls when they are wider than the page, so the table itself can stay full width.
function wrapTables(markdown) {
	return markdown
		.split(/(^```[\s\S]*?^```$)/m)
		.map((part, i) => (i % 2 ? part : part.replace(/(^\|.*\|[ \t]*\n)+/gm, (table) => questionCards(table) ? `${questionCards(table)}\n` : `<div class="table-wrap">\n\n${table}\n</div>\n`)))
		.join('');
}

// In an "Examples" section each recipe's one-line caption becomes its code block's title, so every example
// reads the same way: name in the header, code below, all open for scanning.
function exampleTitles(markdown) {
	return markdown.replace(/^## Examples\n[\s\S]*?(?=^## |(?![\s\S]))/m, (section) =>
		section.replace(/^([^\n`[|#>*-][^\n]{3,120}?)[:.]?\n\n```(\w+)\n/gm, (_, caption, lang) => `\`\`\`${lang} title="${caption.replace(/"/g, "'")}"\n`));
}

// "## Verify report: `.harness/reports/<date>-verify.md`" makes a long heading and a crowded table of contents;
// the heading keeps the name and the next line says where the file goes and how it is named.
function pathHeadings(markdown) {
	return markdown.replace(/^(#{2,3}) ([^`\n]+?): `([^`\n]*\/)([^`/\n]+)`$/gm, (_, hashes, name, dir, file) =>
		`${hashes} ${name}\n\nSaved in \`${dir}\` as \`${file}\`.`);
}

function components(markdown) {
	return wrapTables(exampleTitles(pathHeadings(markdown))).replace(/^```(?:text)?\n([\s\S]*?)^```$/gm, (block, body) => {
		const lines = body.replace(/\n$/, '').split('\n').filter((l) => l.trim());
		return commandList(lines) ?? folderTree(lines) ?? block;
	});
}

function links(markdown) {
	return components(markdown)
		.replace(/\]\((?:\$\{CLAUDE_PLUGIN_ROOT\}\/|plugin\/)?references\/([a-z-]+)\.md(#[^)]*)?\)/g, '](/reference/$1/$2)')
		.replace(/\]\((?!https?:|#|\/)([^)]+)\)/g, `](${blob}$1)`);
}

// The page's meta description: its prose paragraphs as plain text, from the first until there are about
// 100 characters, cut at a word near 155.
function summary(body) {
	const prose = body.replace(/^```[\s\S]*?^```$/gm, '').split(/\n\s*\n/).map((p) => p.trim())
		.filter((p) => p && !/^(#|\||[-*] |\d+\. |>|<)/.test(p));
	let text = '';
	for (const p of prose) {
		text = `${text} ${p.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').replace(/[`*]/g, '')}`.replace(/\s+/g, ' ').trim();
		if (text.length >= 100) break;
	}
	text = text.replace(/:$/, '.');
	if (!text) return null;
	return text.length <= 155 ? text : `${text.slice(0, 154).replace(/\s+\S*$/, '')}…`;
}

function page({ title, order, source, body }) {
	const label = labels[title] ? `\n  label: ${JSON.stringify(labels[title])}` : '';
	const about = summary(body);
	const front = ['---', `title: ${JSON.stringify(title)}`, ...(about ? [`description: ${JSON.stringify(about)}`] : []),
		`sidebar:\n  order: ${order}${label}`, `editUrl: ${edit}${source}`, '---', ''];
	return front.join('\n') + links(body).trim() + '\n';
}

for (const folder of ['start', 'guides', 'reference']) {
	rmSync(join(docs, folder), { recursive: true, force: true });
	mkdirSync(join(docs, folder), { recursive: true });
}

const pages = new Map();
const readme = readFileSync(join(repo, 'README.md'), 'utf8');
const parts = readme.split(/^## (.+)$/m);
for (let i = 1; i < parts.length; i += 2) {
	const title = parts[i].trim();
	const [folder, slug, order] = sections[title] ?? ['guides', slugify(title), 8];
	if (!sections[title]) console.warn(`sync-docs: README section "${title}" has no place in the sidebar map; added to guides`);
	const key = `${folder}/${slug}`;
	const previous = pages.get(key);
	const body = previous ? `${previous.body}\n\n## ${title}\n\n${parts[i + 1]}` : parts[i + 1];
	pages.set(key, { title: previous ? 'Contributing' : title, order, source: 'README.md', body });
}
for (const name of readdirSync(join(repo, 'plugin/references')).filter((f) => f.endsWith('.md'))) {
	const text = readFileSync(join(repo, 'plugin/references', name), 'utf8').replace(/^# .+\n/, '');
	const [title, order] = references[name] ?? [name.replace(/\.md$/, ''), 9];
	pages.set(`reference/${name.replace(/\.md$/, '')}`, { title, order, source: `plugin/references/${name}`, body: text });
}
for (const [key, value] of pages) writeFileSync(join(docs, `${key}.md`), page(value));
console.log(`sync-docs: ${pages.size} pages from README.md and plugin/references/`);
