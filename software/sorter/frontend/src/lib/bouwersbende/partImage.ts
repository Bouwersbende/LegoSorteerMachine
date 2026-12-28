// Brickognize's render of a part in a color. A part listed in any color
// (color -1) has no single render.
export function partImageUrl(partId: string, colorId: string | number): string | null {
	if (String(colorId) === '-1') return null;
	return `https://storage.googleapis.com/brickognize-static/thumbnails/v4.0/part/${encodeURIComponent(partId)}/${encodeURIComponent(String(colorId))}.webp`;
}
