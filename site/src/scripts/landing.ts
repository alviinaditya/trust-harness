// Motion and the small bits of state on the home page. The HTML is complete without it.
import { gsap } from 'gsap';

const $ = <T extends Element = HTMLElement>(sel: string, root: ParentNode = document) => root.querySelector<T>(sel);
const $$ = <T extends Element = HTMLElement>(sel: string, root: ParentNode = document) => Array.from(root.querySelectorAll<T>(sel));
const html = document.documentElement;
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;

export function start() {
	copyButtons();
	termTabs();
	stepTabs();
	decider();
	if (reduce) {
		html.dataset.intro = 'done';
		return;
	}
	// Hide what scrolls in now, under the intro overlay; hiding it when the intro ends made it flash.
	prepReveals();
	magnets();
	flowDiagram();
	tileHovers();
	if (html.dataset.intro === 'play') playIntro();
	else playHero(false);
}

/* Intro: the mascot and wordmark animate in the middle, then fly into the header logo. */
let ending = false;
let safety = 0;
function playIntro() {
	ending = false;
	// The intro always ends on the hero, so the browser must not restore an old scroll position under it.
	history.scrollRestoration = 'manual';
	window.scrollTo(0, 0);
	prepHero();
	const layer = $('[data-intro-layer]')!;
	layer.style.animation = 'none'; // the CSS fallback exit is only for when this script never runs
	const last = $('.trust-intro .l11', layer);
	last?.addEventListener('animationend', (e) => {
		if ((e as AnimationEvent).animationName.includes('trust-intro-lt')) endIntro(false);
	}, { once: true });
	$('[data-skip]', layer)!.onclick = () => {
		layer.style.setProperty('--owsem-intro-unit', '0s');
		setTimeout(() => endIntro(true), 60);
	};
	safety = window.setTimeout(() => endIntro(false), 6800);
}

function endIntro(fast: boolean) {
	if (ending) return;
	ending = true;
	clearTimeout(safety);
	const box = $('[data-introbox]')!;
	const bg = $('[data-introbg]')!;
	const mini = $('[data-logo]')!;
	const a = box.getBoundingClientRect();
	const b = mini.getBoundingClientRect();
	const done = () => {
		html.dataset.intro = 'done';
		gsap.set([box, bg, '[data-skip]'], { clearProps: 'all' });
		playHero(true);
	};
	const tl = gsap.timeline({ delay: fast ? 0 : 0.35, onComplete: done });
	tl.to('[data-skip]', { opacity: 0, duration: 0.2 }, 0)
		.to(box, {
			x: b.left + b.width / 2 - (a.left + a.width / 2),
			y: b.top + b.height / 2 - (a.top + a.height / 2),
			scale: b.width / a.width,
			duration: fast ? 0.6 : 1,
			ease: 'power4.inOut',
		}, 0)
		.to(bg, { opacity: 0, duration: 0.6, ease: 'power2.inOut' }, fast ? 0.1 : 0.4);
}

/* Hero entrance */
let heroPlayed = false;
let prepped = false;
function prepHero() {
	gsap.set('[data-w]', { yPercent: 115 });
	gsap.set('[data-hero],[data-fact],[data-navi]', { opacity: 0, y: 14 });
	prepped = true;
}
function playHero(afterIntro: boolean) {
	if (heroPlayed) return;
	heroPlayed = true;
	const tl = gsap.timeline({ defaults: { ease: 'power3.out' } });
	if (afterIntro && prepped) {
		tl.to('[data-navi]', { opacity: 1, y: 0, duration: 0.5, stagger: 0.05, clearProps: 'opacity,transform' }, 0)
			.to('[data-w]', { yPercent: 0, duration: 0.95, stagger: 0.07, clearProps: 'transform' }, 0.05)
			.to('[data-hero]', { opacity: 1, y: 0, duration: 0.7, stagger: 0.08, clearProps: 'opacity,transform' }, 0.3)
			.to('[data-fact]', { opacity: 1, y: 0, duration: 0.5, stagger: 0.06, clearProps: 'opacity,transform' }, 0.75);
	} else {
		tl.from('[data-navi]', { opacity: 0, y: -8, duration: 0.5, stagger: 0.05, clearProps: 'opacity,transform' }, 0)
			.from('[data-w]', { yPercent: 115, duration: 0.95, stagger: 0.07, clearProps: 'transform' }, 0)
			.from('[data-hero]', { opacity: 0, y: 18, duration: 0.7, stagger: 0.08, clearProps: 'opacity,transform' }, 0.25)
			.from('[data-fact]', { opacity: 0, y: 10, duration: 0.5, stagger: 0.06, clearProps: 'opacity,transform' }, 0.7);
	}
	typeTerm($('[data-term]:not([hidden])')!, 0.85);
	if (!revealsOn) reveals();
}

/* Terminal */
let termTl: gsap.core.Timeline | null = null;
function typeTerm(pane: HTMLElement, delay = 0) {
	if (reduce) return;
	const lines = $$('[data-line]', pane);
	if (!lines.length) return;
	termTl?.kill();
	const [first, ...rest] = lines;
	const n = Math.max(8, (first.textContent || '').length);
	gsap.set(rest, { opacity: 0 });
	const t = gsap.timeline({ delay });
	t.fromTo(first, { clipPath: 'inset(0 100% 0 0)' }, { clipPath: 'inset(0 0% 0 0)', duration: n * 0.03, ease: `steps(${n})`, clearProps: 'clipPath' })
		.to(rest, { opacity: 1, duration: 0.01, stagger: 0.07, clearProps: 'opacity' }, '+=0.2');
	const hl = $('[data-hl="true"]', pane);
	if (hl) t.fromTo(hl, { backgroundColor: 'rgba(242,112,94,0.3)' }, { backgroundColor: 'rgba(242,112,94,0)', duration: 1.4, ease: 'power2.out', clearProps: 'backgroundColor' }, '-=0.2');
	termTl = t;
}
function termTabs() {
	const tabs = $$('[data-termtab]');
	tabs.forEach((tab) => tab.addEventListener('click', () => {
		const key = tab.dataset.termtab!;
		tabs.forEach((t) => t.setAttribute('aria-selected', String(t === tab)));
		$$('[data-term]').forEach((p) => (p.hidden = p.dataset.term !== key));
		typeTerm($(`[data-term="${key}"]`)!);
	}));
}

/* Copy */
function copyButtons() {
	$$('[data-copy]').forEach((btn) => btn.addEventListener('click', async () => {
		try {
			await navigator.clipboard.writeText(btn.dataset.copy!);
			btn.textContent = 'copied ✓';
		} catch {
			btn.textContent = 'select it';
		}
		if (!reduce) gsap.fromTo(btn, { scale: 0.86 }, { scale: 1, duration: 0.45, ease: 'back.out(3)', clearProps: 'transform' });
		setTimeout(() => (btn.textContent = 'copy'), 1600);
	}));
}

/* Magnetic buttons */
function magnets() {
	$$('[data-mag]').forEach((el) => {
		el.addEventListener('pointermove', (e) => {
			const r = el.getBoundingClientRect();
			gsap.to(el, { x: (e.clientX - r.left - r.width / 2) * 0.22, y: (e.clientY - r.top - r.height / 2) * 0.3, duration: 0.35, ease: 'power3.out', overwrite: 'auto' });
		});
		el.addEventListener('pointerleave', () => gsap.to(el, { x: 0, y: 0, duration: 0.7, ease: 'elastic.out(1, 0.45)', overwrite: 'auto', clearProps: 'transform' }));
	});
}

/* The four steps */
function stepTabs() {
	const wrap = $('[data-tabs]')!;
	const ind = $('[data-ind]', wrap)!;
	const btns = $$('[data-stepbtn]', wrap);
	let cur = 0;
	const move = (instant: boolean) => {
		const b = btns[cur];
		const v = { x: b.offsetLeft, y: b.offsetTop, width: b.offsetWidth };
		if (instant || reduce) gsap.set(ind, v);
		else gsap.to(ind, { ...v, duration: 0.5, ease: 'power3.inOut', overwrite: 'auto' });
	};
	btns.forEach((b, i) => b.addEventListener('click', () => {
		if (i === cur) return;
		cur = i;
		btns.forEach((x, j) => x.setAttribute('aria-selected', String(j === i)));
		$$('[data-steppane]').forEach((p, j) => (p.hidden = j !== i));
		move(false);
		if (!reduce) gsap.fromTo($$('[data-pt]', $(`[data-steppane="${i}"]`)!), { opacity: 0, y: 8 }, { opacity: 1, y: 0, duration: 0.45, stagger: 0.06, ease: 'power2.out', clearProps: 'opacity,transform' });
	}));
	requestAnimationFrame(() => move(true));
	new ResizeObserver(() => move(true)).observe(wrap);
}

/* Who decides what */
function decider() {
	const rows = $$('[data-drow]');
	const filters = $$('[data-dfilter]');
	const tile = $('[data-dtile]')!;
	let sel = 0;
	let filter = 'all';
	let touched = false;
	let visible = false;
	const render = (animate: boolean) => {
		rows.forEach((r, i) => {
			r.setAttribute('aria-pressed', String(i === sel));
			r.classList.toggle('faded', filter !== 'all' && r.dataset.kind !== filter);
		});
		filters.forEach((f) => f.setAttribute('aria-pressed', String(f.dataset.dfilter === filter)));
		$$('[data-dbar]').forEach((b) => (b.style.opacity = filter === 'all' || b.dataset.dbar === filter ? '1' : '0.25'));
		$$('[data-dsel]').forEach((p, i) => (p.hidden = i !== sel));
		if (!animate || reduce) return;
		const lines = $$('[data-dline]', $(`[data-dsel="${sel}"]`)!);
		const n = Math.max(8, (lines[0].textContent || '').length);
		gsap.fromTo(lines[0], { clipPath: 'inset(0 100% 0 0)' }, { clipPath: 'inset(0 0% 0 0)', duration: n * 0.025, ease: `steps(${n})`, clearProps: 'clipPath' });
		gsap.fromTo(lines.slice(1), { opacity: 0, x: -4 }, { opacity: 1, x: 0, duration: 0.25, stagger: 0.14, delay: n * 0.025 + 0.1, ease: 'power2.out', clearProps: 'opacity,transform' });
	};
	rows.forEach((r, i) => r.addEventListener('click', () => {
		touched = true;
		if (filter !== 'all' && r.dataset.kind !== filter) filter = 'all';
		sel = i;
		render(true);
	}));
	filters.forEach((f) => f.addEventListener('click', () => {
		touched = true;
		filter = f.dataset.dfilter!;
		if (filter !== 'all' && rows[sel].dataset.kind !== filter) sel = rows.findIndex((r) => r.dataset.kind === filter);
		render(true);
	}));
	if (reduce) return;
	new IntersectionObserver((es) => es.forEach((e) => (visible = e.isIntersecting))).observe(tile);
	const tick = () => setTimeout(() => {
		if (touched) return;
		if (visible) {
			sel = (sel + 1) % rows.length;
			filter = 'all';
			render(true);
		}
		tick();
	}, 3400);
	tick();
}

/* The loop diagram: a dot runs plan → build → verify, fails once, loops back, then passes. */
function flowDiagram() {
	const box = $('[data-flow]')!;
	const wrap = $('[data-flowwrap]')!;
	const N: Record<string, HTMLElement> = {};
	$$('[data-fn]', box).forEach((el) => (N[el.dataset.fn!] = el));
	const fills = $$('[data-ffill]', box);
	const arrows = $$<SVGElement>('[data-farrow]', box);
	const up = $<SVGElement>('[data-fup]', box)!;
	const loop = $('[data-floop]', box)!;
	const dot = $('[data-fdot]', box)!;
	const caps = $$('[data-fcap]', wrap);
	const pt = (el: Element) => {
		const b = box.getBoundingClientRect();
		const r = el.getBoundingClientRect();
		return { x: r.left - b.left + r.width / 2, y: r.top - b.top + r.height / 2 };
	};
	const lp = () => {
		const b = box.getBoundingClientRect();
		const r = loop.getBoundingClientRect();
		return { l: r.left - b.left + 0.5, y: r.bottom - b.top - 0.5 };
	};
	const on = (el: Element, c: string) => () => el.classList.add(c);
	const off = (el: Element, c: string) => () => el.classList.remove(c);
	const cap = (k: number) => () => caps.forEach((c, n) => gsap.to(c, { opacity: n === k ? 1 : 0, y: n === k ? 0 : -4, duration: 0.25, overwrite: 'auto' }));
	const reset = () => [...Object.values(N), loop, dot, up, ...arrows].forEach((el) => el.classList.remove('lit', 'bad', 'ok'));
	const pulse = { scale: 1.07, duration: 0.16, yoyo: true, repeat: 3, ease: 'power1.inOut' };
	const move = { duration: 0.6, ease: 'power1.inOut' };
	const tl = gsap.timeline({ repeat: -1, repeatDelay: 1.2, paused: true, defaults: { ease: 'none' } });
	tl.call(reset)
		.set(fills, { scaleX: 0, transformOrigin: '0% 50%' })
		.set(dot, { x: () => pt(N.plan).x, y: () => pt(N.plan).y, opacity: 0, scale: 1 })
		.call(cap(0))
		.to(dot, { opacity: 1, duration: 0.25 })
		.call(on(N.plan, 'lit'))
		.to({}, { duration: 0.5 })
		.to(dot, { x: () => pt(N.build).x, ...move })
		.to(fills[0], { scaleX: 1, ...move }, '<')
		.call(on(arrows[0], 'lit')).call(on(N.build, 'lit')).call(cap(1))
		.to(N.build, pulse)
		.to(dot, { x: () => pt(N.verify).x, ...move })
		.to(fills[1], { scaleX: 1, ...move }, '<')
		.call(on(arrows[1], 'lit')).call(on(N.verify, 'bad')).call(on(dot, 'bad')).call(on(loop, 'bad')).call(cap(2))
		.to(N.verify, { x: -3, duration: 0.06, yoyo: true, repeat: 5 })
		.to({}, { duration: 0.3 })
		.to(dot, { y: () => lp().y, duration: 0.3 })
		.to(dot, { x: () => lp().l, ...move })
		.call(on(up, 'bad'))
		.to(dot, { y: () => pt(N.build).y, duration: 0.3 })
		.call(off(dot, 'bad')).call(off(N.verify, 'bad')).call(off(loop, 'bad')).call(off(up, 'bad')).call(cap(3))
		.to(N.build, pulse)
		.to(dot, { x: () => pt(N.verify).x, ...move })
		.call(on(N.verify, 'ok')).call(on(dot, 'ok')).call(cap(4))
		.to({}, { duration: 0.35 })
		.to(dot, { x: () => pt(N.pass).x, ...move })
		.to(fills[2], { scaleX: 1, ...move }, '<')
		.call(on(arrows[2], 'ok')).call(on(N.pass, 'ok'))
		.to(dot, { opacity: 0, scale: 2.4, duration: 0.45, ease: 'power2.out' })
		.to(N.pass, { scale: 1.1, duration: 0.16, yoyo: true, repeat: 1, ease: 'power1.inOut' }, '<')
		.to({}, { duration: 1 });
	new ResizeObserver(() => tl.invalidate()).observe(box);
	new IntersectionObserver((es) => es.forEach((e) => (e.isIntersecting ? tl.play() : tl.pause()))).observe(wrap);
}

/* Scroll reveals, bars and counters */
let revealsOn = false;
function countUp(el: HTMLElement, dur: number, delay: number) {
	const end = parseFloat(el.dataset.count || '0');
	if (!end) return;
	const o = { v: 0 };
	el.textContent = '0';
	gsap.to(o, { v: end, duration: dur, delay, ease: 'power2.out', onUpdate: () => (el.textContent = String(Math.round(o.v))), onComplete: () => (el.textContent = String(end)) });
}
// Bento pictures play in from empty to their finished state; without this code they simply show finished.
function runBars(box: HTMLElement, delay: number) {
	const line = $<SVGPathElement>('[data-line]', box);
	if (line) {
		const len = line.getTotalLength();
		gsap.fromTo(line, { strokeDasharray: len, strokeDashoffset: len }, { strokeDashoffset: 0, duration: 1.4, delay, ease: 'power2.inOut', clearProps: 'strokeDasharray,strokeDashoffset' });
	}
	gsap.fromTo($$('[data-area]', box), { opacity: 0 }, { opacity: 1, duration: 1, delay: delay + 0.5, ease: 'power2.out', clearProps: 'opacity' });
	gsap.fromTo($$('[data-cpt]', box), { opacity: 0, scale: 0.4, transformOrigin: '50% 50%' }, { opacity: 1, scale: 1, duration: 0.5, delay: delay + 0.15, stagger: 0.26, ease: 'back.out(2.5)', clearProps: 'opacity,scale' });
	$$('[data-count]', box).forEach((el, i) => countUp(el, 0.8, delay + 0.15 + i * 0.26));
	const conv = $('[data-conv]', box);
	if (conv) gsap.fromTo(conv, { opacity: 0, x: -6 }, { opacity: 1, x: 0, duration: 0.5, delay: delay + 1.5, ease: 'power2.out', clearProps: 'opacity,transform' });
}
const tileAnims: Record<string, (tile: HTMLElement, delay: number) => void> = {
	bars: runBars,
	count: (tile, delay) => {
		$$('[data-count]', tile).forEach((c) => countUp(c, 1.4, delay + 0.1));
		gsap.fromTo($$('.dline', tile), { opacity: 0, x: -8 }, { opacity: 1, x: 0, duration: 0.5, delay, stagger: 0.06, ease: 'power2.out', clearProps: 'opacity,transform' });
	},
	grades: (tile, delay) => {
		gsap.fromTo($$('[data-meter]', tile), { scaleX: 0 }, { scaleX: 1, duration: 1, delay, stagger: 0.1, ease: 'power3.out', clearProps: 'transform' });
		gsap.fromTo($$('.grade', tile), { opacity: 0, y: 6 }, { opacity: 1, y: 0, duration: 0.4, delay: delay + 0.5, stagger: 0.1, ease: 'back.out(3)', clearProps: 'opacity,transform' });
	},
	runs: (tile, delay) => {
		gsap.fromTo($$('[data-cached]', tile), { opacity: 0, x: -6 }, { opacity: 1, x: 0, duration: 0.4, delay, stagger: 0.12, ease: 'power2.out', clearProps: 'opacity,transform' });
		gsap.fromTo($$('[data-rbar]', tile), { scaleX: 0 }, { scaleX: 1, duration: 1.2, delay: delay + 0.3, ease: 'power2.inOut', clearProps: 'transform' });
	},
};
const revealEls = () => $$('[data-reveal],[data-plus]');
const revealTarget = (el: HTMLElement) => (el.classList.contains('tile') ? Array.from(el.children) : el);
function prepReveals() {
	revealEls().forEach((el) => {
		if (el.hasAttribute('data-plus')) gsap.set(el, { opacity: 0 });
		else gsap.set(revealTarget(el), { opacity: 0, y: 24 });
	});
}
function reveals() {
	revealsOn = true;
	const els = revealEls();
	const target = revealTarget;
	const show = (list: HTMLElement[]) => {
		list.sort((a, b) => (a.compareDocumentPosition(b) & 4 ? -1 : 1));
		list.forEach((el, i) => {
			const d = i * 0.08;
			if (el.hasAttribute('data-plus')) gsap.fromTo(el, { rotation: -90, opacity: 0 }, { rotation: 0, opacity: 1, duration: 0.8, delay: d, ease: 'power3.out', clearProps: 'transform,opacity' });
			else gsap.to(target(el), { opacity: 1, y: 0, duration: 0.8, delay: d, stagger: 0.05, ease: 'power3.out', clearProps: 'opacity,transform' });
			tileAnims[el.dataset.on ?? '']?.(el, d + 0.2);
		});
	};
	const io = new IntersectionObserver((entries) => {
		const hit = entries.filter((e) => e.isIntersecting).map((e) => e.target as HTMLElement);
		hit.forEach((t) => io.unobserve(t));
		if (hit.length) show(hit);
	}, { threshold: 0.12 });
	els.forEach((e) => io.observe(e));
}

/* Bento hovers: a soft light follows the cursor, and a tile's picture replays instead of the border thickening. */
function tileHovers() {
	// Looping motion in the pictures runs only while its tile is on screen.
	const live = new IntersectionObserver((es) => es.forEach((e) => e.target.classList.toggle('live', e.isIntersecting)), { rootMargin: '40px' });
	$$('.tile').forEach((tile) => live.observe(tile));
	$$('.tile').forEach((tile) => {
		tile.addEventListener('pointermove', (e) => {
			const r = tile.getBoundingClientRect();
			tile.style.setProperty('--mx', `${e.clientX - r.left}px`);
			tile.style.setProperty('--my', `${e.clientY - r.top}px`);
		});
		let busy = false;
		const replay = () => {
			if (busy || !revealsOn) return;
			busy = true;
			tileAnims[tile.dataset.on ?? '']?.(tile, 0);
			setTimeout(() => (busy = false), 1600);
		};
		if (tile.dataset.on) tile.addEventListener('pointerenter', replay);
	});
}
