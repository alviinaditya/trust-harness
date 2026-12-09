// Docs behaviour. The ClientRouter runs this module once; the header and sidebar persist across pages,
// so listeners on them are bound once and anything tied to the current page is redone on astro:page-load.
import { navigate } from 'astro:transitions/client';

type Hit = { url: string; title: string; excerpt: string; section?: string };
type Pagefind = { debouncedSearch: (q: string) => Promise<{ results: { data: () => Promise<any> }[] } | null> };

const $ = <T extends Element>(sel: string) => document.querySelector<T>(sel);
const $$ = <T extends Element>(sel: string) => [...document.querySelectorAll<T>(sel)];

export function setupDocs() {
	menu();
	search();
	copyCommands();
	// The persisted header is moved into each new page, which restarts its CSS animations; from the second page
	// on, the logo's sequence runs at zero length so it shows finished instead of replaying.
	document.addEventListener('astro:before-swap', () => $<HTMLElement>('.dh .trust-intro')?.style.setProperty('--owsem-intro-unit', '0s'));
	document.addEventListener('astro:page-load', () => {
		markCurrent();
		tableOfContents();
	});
}

function setMenu(open: boolean) {
	document.documentElement.classList.toggle('menu-open', open);
	$('[data-menu]')?.setAttribute('aria-expanded', String(open));
}

function menu() {
	$('[data-menu]')?.addEventListener('click', () => setMenu(!document.documentElement.classList.contains('menu-open')));
	document.addEventListener('click', (e) => {
		if ((e.target as Element).closest('[data-menu-close]')) setMenu(false);
	});
	document.addEventListener('keydown', (e) => e.key === 'Escape' && setMenu(false));
	document.addEventListener('astro:after-swap', () => setMenu(false));
}

// The sidebar is persisted, so the server-rendered aria-current goes stale after a client-side move.
function markCurrent() {
	const here = location.pathname.replace(/\/?$/, '/');
	for (const a of $$<HTMLAnchorElement>('.ds a')) {
		if (a.pathname === here) a.setAttribute('aria-current', 'page');
		else a.removeAttribute('aria-current');
	}
	const current = $<HTMLElement>('.ds a[aria-current]');
	const ds = $<HTMLElement>('.ds');
	if (current && ds) {
		const top = current.offsetTop - ds.offsetTop;
		if (top < ds.scrollTop || top > ds.scrollTop + ds.clientHeight - 60) ds.scrollTop = top - ds.clientHeight / 3;
	}
}

// Highlights the heading being read; the accent bar slides to it.
let onScroll: (() => void) | undefined;
function tableOfContents() {
	if (onScroll) window.removeEventListener('scroll', onScroll);
	onScroll = undefined;
	const links = $$<HTMLAnchorElement>('[data-tocitem]');
	const bar = $<HTMLElement>('[data-tocind]');
	if (!links.length || !bar) return;
	const heads = links.map((a) => document.getElementById(a.dataset.tocitem!)).filter(Boolean) as HTMLElement[];
	let raf = 0;
	const update = () => {
		raf = 0;
		let i = 0;
		heads.forEach((h, n) => { if (h.getBoundingClientRect().top < 140) i = n; });
		if (innerHeight + scrollY >= document.documentElement.scrollHeight - 4) i = heads.length - 1;
		const id = heads[i]?.id;
		links.forEach((a) => a.classList.toggle('on', a.dataset.tocitem === id));
		const on = links.find((a) => a.dataset.tocitem === id);
		if (on) {
			bar.style.transform = `translateY(${on.offsetTop}px)`;
			bar.style.height = `${on.offsetHeight}px`;
		}
	};
	onScroll = () => { if (!raf) raf = requestAnimationFrame(update); };
	window.addEventListener('scroll', onScroll, { passive: true });
	update();
}

// Pagefind indexes the built site, so search works in `npm run build` + preview, not in `astro dev`.
function search() {
	const dialog = $<HTMLDialogElement>('[data-search]');
	const input = $<HTMLInputElement>('[data-search-input]');
	const out = $<HTMLElement>('[data-search-results]');
	if (!dialog || !input || !out) return;
	let pagefind: Pagefind | null | undefined;
	let hits: HTMLAnchorElement[] = [];
	let sel = 0;

	const load = async () => {
		if (pagefind !== undefined) return pagefind;
		try {
			const url = '/pagefind/pagefind.js';
			pagefind = await import(/* @vite-ignore */ url);
		} catch {
			pagefind = null;
		}
		return pagefind;
	};
	const open = () => {
		if (dialog.open) return;
		dialog.showModal();
		input.select();
		load();
	};
	const select = (n: number) => {
		sel = Math.max(0, Math.min(n, hits.length - 1));
		hits.forEach((h, i) => h.setAttribute('aria-selected', String(i === sel)));
		hits[sel]?.scrollIntoView({ block: 'nearest' });
	};
	const render = (list: Hit[], q: string) => {
		out.replaceChildren();
		if (!list.length) {
			out.innerHTML = `<div class="sd-empty"></div>`;
			out.firstElementChild!.textContent = `No page mentions “${q}”.`;
		}
		hits = list.map((h) => {
			const a = document.createElement('a');
			a.className = 'sd-hit';
			a.href = h.url;
			a.innerHTML = `<div class="t"><span></span>${h.section ? '<span class="mono"></span>' : ''}</div><div class="x">${h.excerpt}</div>`;
			a.querySelector('.t span')!.textContent = h.title;
			if (h.section) a.querySelector('.t .mono')!.textContent = h.section;
			out.append(a);
			return a;
		});
		select(0);
	};

	let ticket = 0;
	input.addEventListener('input', async () => {
		const q = input.value.trim();
		const mine = ++ticket;
		if (!q) return out.replaceChildren();
		const pf = await load();
		if (!pf) {
			out.innerHTML = '<div class="sd-empty">Search is built with the site: run <code>npm run build</code> and <code>npm run preview</code>.</div>';
			return;
		}
		const res = await pf.debouncedSearch(q);
		if (!res || mine !== ticket) return;
		const data = await Promise.all(res.results.slice(0, 8).map((r) => r.data()));
		if (mine !== ticket) return;
		render(
			data.map((d) => {
				const sub = d.sub_results?.find((s: any) => s.url !== d.url);
				return { url: sub?.url ?? d.url, title: d.meta.title, section: sub?.title, excerpt: sub?.excerpt ?? d.excerpt };
			}),
			q,
		);
	});
	input.addEventListener('keydown', (e) => {
		if (e.key === 'ArrowDown') { e.preventDefault(); select(sel + 1); }
		if (e.key === 'ArrowUp') { e.preventDefault(); select(sel - 1); }
		if (e.key === 'Enter' && hits[sel]) { e.preventDefault(); go(hits[sel].href); }
	});
	const go = (href: string) => {
		dialog.close();
		navigate(href);
	};
	out.addEventListener('click', (e) => {
		const a = (e.target as Element).closest<HTMLAnchorElement>('.sd-hit');
		if (!a || e.metaKey || e.ctrlKey) return;
		e.preventDefault();
		go(a.href);
	});
	dialog.addEventListener('click', (e) => { if (e.target === dialog) dialog.close(); });
	$('[data-search-close]')?.addEventListener('click', () => dialog.close());
	$('[data-search-open]')?.addEventListener('click', open);
	document.addEventListener('keydown', (e) => {
		const typing = (e.target as Element).closest('input, textarea, [contenteditable]');
		if ((e.key === 'k' && (e.metaKey || e.ctrlKey)) || (e.key === '/' && !typing)) {
			e.preventDefault();
			open();
		}
	});
}

// Command lists: clicking a command copies it, and its hint says so for a moment.
function copyCommands() {
	document.addEventListener('click', async (e) => {
		const btn = (e.target as Element).closest<HTMLElement>('.cmd[data-copy]');
		if (!btn) return;
		const hint = btn.querySelector('.cmd-hint');
		try {
			await navigator.clipboard.writeText(btn.dataset.copy!);
			if (hint) {
				hint.textContent = 'copied';
				hint.classList.add('on');
				setTimeout(() => { hint.textContent = 'copy'; hint.classList.remove('on'); }, 1400);
			}
		} catch {}
	});
}
