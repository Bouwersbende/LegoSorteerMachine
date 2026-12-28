<!--
	Which bin takes the rejected pieces. Shows only on a machine with a discard
	bin (discard.enabled in its machine.toml).
-->
<script lang="ts">
	import Alert from '$lib/components/ui/Alert.svelte';
	import Panel from '$lib/components/ui/Panel.svelte';
	import Select from '$lib/components/ui/Select.svelte';

	type DiscardChoice = {
		layer_index: number;
		section_index: number;
		bin_index: number;
		category_ids: string[];
		is_discard: boolean;
	};

	let {
		baseUrl,
		categoryName,
		onerror
	}: {
		baseUrl: string;
		categoryName: (id: string) => string;
		onerror: (message: string) => void;
	} = $props();

	let enabled = $state(false);
	let bins = $state<DiscardChoice[]>([]);
	let saving = $state(false);

	const keyOf = (bin: DiscardChoice) => `${bin.layer_index}-${bin.section_index}-${bin.bin_index}`;
	const chosen = $derived(bins.find((bin) => bin.is_discard));
	const options = $derived(
		bins.map((bin) => ({
			value: keyOf(bin),
			label: `Layer ${bin.layer_index + 1}, section ${bin.section_index + 1}, bin ${bin.bin_index + 1}`,
			hint: bin.category_ids.map(categoryName).join(', ') || 'No category'
		}))
	);

	function show(data: { enabled: boolean; bins: DiscardChoice[] }) {
		enabled = data.enabled;
		bins = data.bins;
	}

	async function load(url: string) {
		try {
			const res = await fetch(`${url}/api/bouwersbende/discard`);
			if (res.ok && url === baseUrl) show(await res.json());
		} catch {
			// The page already says when the machine does not answer.
		}
	}

	async function choose(key: string) {
		const bin = bins.find((candidate) => keyOf(candidate) === key);
		if (!bin || bin.is_discard) return;
		saving = true;
		try {
			const res = await fetch(`${baseUrl}/api/bouwersbende/discard`, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({
					layer_index: bin.layer_index,
					section_index: bin.section_index,
					bin_index: bin.bin_index
				})
			});
			const data = await res.json();
			if (!res.ok) throw new Error(data.detail ?? `HTTP ${res.status}`);
			show(data);
		} catch (cause) {
			onerror(`The discard bin was not changed: ${cause instanceof Error ? cause.message : cause}`);
		} finally {
			saving = false;
		}
	}

	$effect(() => {
		void load(baseUrl);
	});
</script>

{#if enabled}
	<Panel title="Discard bin">
		<div class="flex flex-col gap-3">
			<p class="text-sm text-ink-muted">
				Rejected and unrecognised pieces go to this bin instead of the bucket.
			</p>
			{#if !chosen}
				<Alert tone="warning">
					No discard bin is chosen. The machine stops at the first rejected piece.
				</Alert>
			{/if}
			<Select
				class="max-w-md"
				label="Discard bin"
				placeholder="Choose a bin"
				value={chosen ? keyOf(chosen) : undefined}
				{options}
				disabled={saving}
				onchange={(key) => void choose(key)}
			/>
		</div>
	</Panel>
{/if}
