<script lang="ts">
	let { uuid, endpointBase }: { uuid: string; endpointBase: string } = $props();
	type Upload = { id: string; label: string; n_images: number; status: number | null };
	let open = $state(false);
	let loading = $state(false);
	let error = $state('');
	let requests = $state<Upload[]>([]);

	async function showUploads() {
		open = !open;
		if (!open) return;
		loading = true;
		error = '';
		try {
			const response = await fetch(
				`${endpointBase}/api/pieces/${encodeURIComponent(uuid)}/brickognize-uploads`
			);
			if (!response.ok) throw new Error(`Could not load uploads (${response.status})`);
			requests = (await response.json()).requests;
		} catch (e) {
			error = e instanceof Error ? e.message : 'Could not load uploads';
		} finally {
			loading = false;
		}
	}
</script>

<div class="border-t border-border p-3">
	<button
		type="button"
		class="text-sm text-primary underline"
		onclick={showUploads}
		aria-expanded={open}
	>
		Exact Brickognize uploads
	</button>
	{#if open}
		<p class="mt-2 text-sm text-text-muted">
			These are the actual uploaded JPEG files. Open an image to inspect it at full size or save it
			for a manual Brickognize test.
		</p>
		{#if loading}
			<p class="mt-2 text-sm text-text-muted">Loading uploads…</p>
		{:else if error}
			<p class="mt-2 text-sm text-danger">{error}</p>
		{:else if requests.length === 0}
			<p class="mt-2 text-sm text-text-muted">
				No exact uploads retained for this piece. Recording starts after this update; older requests
				are removed after 200 requests or 100 MB.
			</p>
		{:else}
			{#each requests as request (request.id)}
				<div class="mt-3">
					<div class="mb-2 flex items-center gap-3 text-sm">
						<span class="font-semibold"
							>{request.label} · {request.n_images} image{request.n_images === 1 ? '' : 's'}</span
						>
						{#if request.status !== null}
							<a
								class="text-primary underline"
								href={`${endpointBase}/api/brickognize-uploads/${request.id}/response`}
								target="_blank"
								rel="noreferrer"
								>Raw response · {request.status === 0
									? 'request failed'
									: `HTTP ${request.status}`}</a
							>
						{:else}
							<span class="text-text-muted">No response recorded yet</span>
						{/if}
					</div>
					<div class="flex flex-wrap gap-2">
						{#each Array(request.n_images) as _, i (i)}
							{@const src = `${endpointBase}/api/brickognize-uploads/${request.id}/images/${i}`}
							<a
								href={src}
								target="_blank"
								rel="noreferrer"
								class="border border-border bg-white"
								title="Open exact uploaded JPEG"
							>
								<img
									{src}
									alt={`${request.label} uploaded JPEG ${i + 1}`}
									class="h-40 w-40 object-contain"
									loading="lazy"
								/>
								<span class="block border-t border-border px-2 py-1 text-xs text-text-muted"
									>JPEG {i + 1} · open / save</span
								>
							</a>
						{/each}
					</div>
				</div>
			{/each}
		{/if}
	{/if}
</div>
