// @ts-check
import { defineConfig } from 'astro/config';
import expressiveCode from 'astro-expressive-code';

export default defineConfig({
	site: 'https://th.owsem.id',
	// Docs pages load on hover; with the ClientRouter in the docs layout, moving between them never reloads.
	prefetch: { prefetchAll: true, defaultStrategy: 'hover' },
	integrations: [expressiveCode()],
});
