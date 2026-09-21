export type MissingPieceCategory = {
	category_id: string;
	label: string;
	max_count: number;
	sorted_in_bin: number;
};

export type MissingPiece = {
	part_key: string;
	expected_total: number;
	sorted_so_far: number;
	missing: number;
	per_category: MissingPieceCategory[];
};

type JsonError = { detail?: string };

async function unwrap<T>(res: Response): Promise<T> {
	if (!res.ok) {
		const body = (await res.json().catch(() => null)) as JsonError | null;
		throw new Error(body?.detail ?? `HTTP ${res.status}`);
	}
	return (await res.json()) as T;
}

export async function fetchMissingPieces(
	baseUrl: string
): Promise<{ ok: boolean; missing_pieces: MissingPiece[]; total_missing_types: number }> {
	return unwrap(await fetch(`${baseUrl}/api/sorting-profiles/missing-pieces`));
}
