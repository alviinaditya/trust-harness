// Code blocks for the docs: the Night Shift panel, with a window header on every block.
import { defineEcConfig } from 'astro-expressive-code';
import { dafny, tla } from './src/lib/grammars.mjs';

export default defineEcConfig({
	themes: ['github-dark-default'],
	shiki: { langs: [dafny, tla] },
	// Every block gets the same window header as the home page: dots on the left, copy on the right.
	defaultProps: { frame: 'terminal' },
	styleOverrides: {
		borderRadius: '8px',
		borderColor: '#34373d',
		codeBackground: '#121316',
		codeFontFamily: "'Geist Mono Variable', ui-monospace, monospace",
		codeFontSize: '0.8125rem',
		codeLineHeight: '1.7',
		uiFontFamily: "'Geist Variable', system-ui, sans-serif",
		frames: {
			shadowColor: 'transparent',
			editorTabBarBackground: '#121316',
			editorActiveTabBackground: '#121316',
			terminalTitlebarBackground: '#121316',
			terminalBackground: '#121316',
			terminalTitlebarDotsForeground: '#34373d',
			terminalTitlebarDotsOpacity: '1',
			terminalTitlebarBorderBottomColor: '#24262b',
			terminalTitlebarForeground: '#62666e',
			tooltipSuccessBackground: '#a6e35f',
			tooltipSuccessForeground: '#0c0d0f',
		},
	},
});
