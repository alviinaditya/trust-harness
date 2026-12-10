import { defineCollection } from 'astro:content';
import { z } from 'astro/zod';
import { glob } from 'astro/loaders';

// Pages are written by scripts/sync-docs.mjs from README.md and plugin/references/; this schema matches what it writes.
export const collections = {
	docs: defineCollection({
		loader: glob({ pattern: '**/*.md', base: './src/content/docs' }),
		schema: z.object({
			title: z.string(),
			description: z.string().optional(),
			sidebar: z.object({ order: z.number(), label: z.string().optional() }),
			editUrl: z.string().url(),
		}),
	}),
};
