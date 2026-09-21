<script lang="ts">
	import { onMount } from 'svelte';
	import { RefreshCw } from 'lucide-svelte';
	import { getBackendHttpBase, machineHttpBaseUrlFromWsUrl } from '$lib/backend';
	import { fetchMissingPieces, type MissingPiece } from '$lib/api/missing-pieces';
	import AppHeader from '$lib/components/AppHeader.svelte';
	import PieceThumb from '$lib/components/PieceThumb.svelte';
	import Spinner from '$lib/components/Spinner.svelte';
	import type { LayerInfo } from '$lib/components/bins/types';
	import { getMachinesContext } from '$lib/machines/context';
	import { fetchLegoColors, swatchHex, type BrickLinkColor } from '$lib/pieces/colors';
	import { bricklinkParts } from '$lib/stores/bricklinkParts.svelte';

	type ParsedPart = {
		partId: string;
		colorId: string;
	};

	type GroupPiece = {
		piece: MissingPiece;
		missing: number;
		expected: number;
		sorted: number;
		parsed: ParsedPart;
	};

	type MissingGroup = {
		categoryId: string;
		label: string;
		binLabels: string[];
		pieces: GroupPiece[];
		totalMissing: number;
	};

	const manager = getMachinesContext();
	let activeBaseUrl = $state(baseUrl());
	let missingPieces = $state<MissingPiece[]>([]);
	let layers = $state<LayerInfo[]>([]);
	let colors = $state<BrickLinkColor[]>([]);
	let loading = $state(true);
	let refreshing = $state(false);
	let error = $state<string | null>(null);
	let updatedAt = $state<Date | null>(null);

	const colorById = $derived(new Map(colors.map((color) => [String(color.id), color])));
	const totalMissing = $derived(missingPieces.reduce((sum, piece) => sum + piece.missing, 0));
	const groups = $derived.by(buildGroups);

	function baseUrl(): string {
		return (
			machineHttpBaseUrlFromWsUrl(
				manager.selectedMachine?.status === 'connected' ? manager.selectedMachine.url : null
			) ?? getBackendHttpBase()
		);
	}

	function parsePartKey(partKey: string): ParsedPart {
		const separator = partKey.indexOf('-');
		if (separator < 1 || separator === partKey.length - 1) {
			return { colorId: '', partId: partKey };
		}
		return {
			colorId: partKey.slice(0, separator),
			partId: partKey.slice(separator + 1)
		};
	}

	function bricklinkImageUrl(parsed: ParsedPart): string | null {
		if (!parsed.colorId || !parsed.partId) return null;
		return `https://img.bricklink.com/ItemImage/PN/${encodeURIComponent(parsed.colorId)}/${encodeURIComponent(parsed.partId)}.png`;
	}

	function binLabelsByCategory(): Map<string, string[]> {
		const result = new Map<string, string[]>();
		for (const layer of layers) {
			for (const bin of layer.bins) {
				for (const categoryId of bin.category_ids) {
					const label = `Bin ${bin.global_index + 1}`;
					const existing = result.get(categoryId) ?? [];
					if (!existing.includes(label)) result.set(categoryId, [...existing, label]);
				}
			}
		}
		return result;
	}

	function buildGroups(): MissingGroup[] {
		const bins = binLabelsByCategory();
		const result = new Map<string, MissingGroup>();
		for (const piece of missingPieces) {
			const parsed = parsePartKey(piece.part_key);
			for (const category of piece.per_category) {
				const missing = Math.max(0, category.max_count - category.sorted_in_bin);
				if (missing === 0) continue;
				let group = result.get(category.category_id);
				if (!group) {
					group = {
						categoryId: category.category_id,
						label: category.label || category.category_id,
						binLabels: bins.get(category.category_id) ?? [],
						pieces: [],
						totalMissing: 0
					};
					result.set(category.category_id, group);
				}
				group.pieces.push({
					piece,
					missing,
					expected: category.max_count,
					sorted: category.sorted_in_bin,
					parsed
				});
				group.totalMissing += missing;
			}
		}
		return [...result.values()]
			.map((group) => ({
				...group,
				pieces: group.pieces.sort(
					(a, b) => b.missing - a.missing || a.parsed.partId.localeCompare(b.parsed.partId)
				)
			}))
			.sort((a, b) => {
				const aBin = Number(a.binLabels[0]?.replace(/\D/g, '')) || Number.MAX_SAFE_INTEGER;
				const bBin = Number(b.binLabels[0]?.replace(/\D/g, '')) || Number.MAX_SAFE_INTEGER;
				return aBin - bBin || a.label.localeCompare(b.label);
			});
	}

	function colorName(colorId: string): string {
		return colorById.get(colorId)?.name ?? (colorId ? `Color ${colorId}` : 'Unknown color');
	}

	function colorHex(colorId: string): string | null {
		return swatchHex(colorById.get(colorId)?.rgb);
	}

	function partName(partId: string): string {
		return bricklinkParts.get(partId)?.name || `Part ${partId}`;
	}

	async function loadData(showRefreshState = false) {
		if (showRefreshState) refreshing = true;
		try {
			const currentBaseUrl = baseUrl();
			const [missingResult, layoutResult] = await Promise.all([
				fetchMissingPieces(currentBaseUrl),
				fetch(`${currentBaseUrl}/api/bins/layout`).then(async (res) => {
					if (!res.ok) throw new Error(`Bin layout: HTTP ${res.status}`);
					return res.json() as Promise<{ layers?: LayerInfo[] }>;
				})
			]);
			if (!missingResult.ok) {
				throw new Error('The active sorting profile does not contain a set inventory.');
			}
			missingPieces = missingResult.missing_pieces ?? [];
			layers = layoutResult.layers ?? [];
			error = null;
			updatedAt = new Date();
			for (const piece of missingPieces) {
				const { partId } = parsePartKey(piece.part_key);
				if (partId) void bricklinkParts.fetch(currentBaseUrl, partId);
			}
		} catch (e: unknown) {
			error = e instanceof Error ? e.message : 'Failed to load missing pieces';
		} finally {
			loading = false;
			refreshing = false;
		}
	}

	onMount(() => {
		void loadData();
		void fetchLegoColors(baseUrl())
			.then((result) => (colors = result))
			.catch(() => {});
		const interval = window.setInterval(() => {
			if (!document.hidden) void loadData();
		}, 5000);
		return () => window.clearInterval(interval);
	});

	$effect(() => {
		const nextBaseUrl = baseUrl();
		if (nextBaseUrl === activeBaseUrl) return;
		activeBaseUrl = nextBaseUrl;
		missingPieces = [];
		layers = [];
		colors = [];
		loading = true;
		error = null;
		void loadData();
		void fetchLegoColors(nextBaseUrl)
			.then((result) => (colors = result))
			.catch(() => {});
	});
</script>

<svelte:head><title>Sorter - Missing Pieces</title></svelte:head>

<div class="min-h-screen bg-bg text-text">
	<AppHeader />
	<main class="p-4 sm:p-6">
		<div class="mx-auto max-w-[1600px]">
			<div class="mb-5 flex flex-wrap items-start justify-between gap-4">
				<div>
					<div class="text-xs font-semibold tracking-wider text-text-muted uppercase">
						Active sorting profile
					</div>
					<h1 class="mt-1 text-2xl font-bold text-text">Missing Pieces</h1>
					<p class="mt-1 max-w-2xl text-sm leading-6 text-text-muted">
						LEGO pieces that are still needed, grouped by their assigned bin.
					</p>
				</div>
				<button
					type="button"
					onclick={() => void loadData(true)}
					disabled={refreshing || loading}
					class="setup-button-secondary inline-flex items-center gap-2 px-3.5 py-2 text-sm font-medium text-text transition-colors disabled:cursor-not-allowed disabled:opacity-50"
				>
					<RefreshCw size={16} class={refreshing ? 'animate-spin' : ''} />
					Refresh
				</button>
			</div>

			{#if !loading && missingPieces.length > 0}
				<div class="mb-5 grid gap-px border border-border bg-border sm:grid-cols-3">
					<div class="bg-surface px-4 py-3">
						<div class="text-xs font-semibold tracking-wider text-text-muted uppercase">
							Still needed
						</div>
						<div class="mt-1 text-2xl font-bold text-text tabular-nums">{totalMissing}</div>
					</div>
					<div class="bg-surface px-4 py-3">
						<div class="text-xs font-semibold tracking-wider text-text-muted uppercase">
							Different pieces
						</div>
						<div class="mt-1 text-2xl font-bold text-text tabular-nums">{missingPieces.length}</div>
					</div>
					<div class="bg-surface px-4 py-3">
						<div class="text-xs font-semibold tracking-wider text-text-muted uppercase">
							Bins with shortages
						</div>
						<div class="mt-1 text-2xl font-bold text-text tabular-nums">{groups.length}</div>
					</div>
				</div>
			{/if}

			{#if error}
				<div class="mb-5 border border-danger/40 bg-danger/[0.06] px-4 py-3">
					<div class="text-xs font-semibold tracking-wider text-danger-dark uppercase">
						Could not load missing pieces
					</div>
					<div class="mt-1 text-sm text-text">{error}</div>
				</div>
			{/if}

			{#if loading}
				<div class="flex min-h-64 items-center justify-center border border-border bg-surface">
					<div class="flex items-center gap-3 text-sm text-text-muted">
						<Spinner size={18} class="text-primary" />
						Loading missing pieces…
					</div>
				</div>
			{:else if groups.length === 0 && !error}
				<div
					class="flex min-h-72 flex-col items-center justify-center border border-border bg-surface px-6 text-center"
				>
					<div
						class="flex h-12 w-12 items-center justify-center bg-success text-xl font-bold text-white"
					>
						✓
					</div>
					<h2 class="mt-4 text-xl font-bold text-text">Nothing is missing</h2>
					<p class="mt-1 text-sm text-text-muted">
						Every required LEGO piece in the active profile has been scanned.
					</p>
				</div>
			{:else}
				<div class="space-y-5">
					{#each groups as group (group.categoryId)}
						<section class="border border-border bg-surface">
							<header
								class="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-bg px-4 py-3"
							>
								<div>
									<div class="flex flex-wrap items-center gap-2">
										{#if group.binLabels.length > 0}
											{#each group.binLabels as binLabel}
												<span
													class="bg-primary px-2 py-1 text-xs font-semibold tracking-wide text-primary-contrast uppercase"
													>{binLabel}</span
												>
											{/each}
										{:else}
											<span
												class="border border-warning/50 bg-warning/[0.08] px-2 py-1 text-xs font-semibold tracking-wide text-warning-dark uppercase"
												>Unassigned</span
											>
										{/if}
										<h2 class="text-base font-semibold text-text">{group.label}</h2>
									</div>
								</div>
								<div class="text-sm text-text-muted tabular-nums">
									<span class="font-semibold text-text">{group.totalMissing}</span> missing · {group
										.pieces.length}
									{group.pieces.length === 1 ? 'type' : 'types'}
								</div>
							</header>

							<div class="grid gap-px bg-border sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
								{#each group.pieces as item (`${group.categoryId}:${item.piece.part_key}`)}
									{@const color = colorById.get(item.parsed.colorId)}
									<article class="flex min-w-0 gap-4 bg-surface p-4">
										<div class="h-28 w-28 shrink-0 border border-border bg-bg p-2">
											<PieceThumb
												src={bricklinkImageUrl(item.parsed)}
												alt={`${partName(item.parsed.partId)} in ${colorName(item.parsed.colorId)}`}
												fallbackText={item.parsed.partId}
											/>
										</div>
										<div class="flex min-w-0 flex-1 flex-col">
											<div class="line-clamp-2 text-sm leading-5 font-semibold text-text">
												{partName(item.parsed.partId)}
											</div>
											<div class="mt-1 font-mono text-xs text-text-muted">{item.parsed.partId}</div>
											<div class="mt-2 flex items-center gap-2 text-xs text-text-muted">
												<span
													class="h-3.5 w-3.5 shrink-0 border border-black/15"
													style:background-color={colorHex(item.parsed.colorId) ?? undefined}
												></span>
												<span class="truncate">{color?.name ?? colorName(item.parsed.colorId)}</span
												>
											</div>
											<div class="mt-auto flex items-end justify-between gap-3 pt-3">
												<div class="text-xs text-text-muted tabular-nums">
													{item.sorted} / {item.expected} scanned
												</div>
												<div
													class="flex h-10 min-w-10 items-center justify-center bg-danger px-2.5 text-xl font-bold text-white tabular-nums"
													title={`${item.missing} missing`}
												>
													{item.missing}
												</div>
											</div>
										</div>
									</article>
								{/each}
							</div>
						</section>
					{/each}
				</div>
			{/if}

			{#if updatedAt && !loading}
				<p class="mt-4 text-right text-xs text-text-muted">
					Updated {updatedAt.toLocaleTimeString()}
				</p>
			{/if}
		</div>
	</main>
</div>
