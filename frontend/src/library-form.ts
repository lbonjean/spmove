export function libraryOptions(mode: string, limit: string | number | null) {
  if (mode !== 'history' && mode !== 'current') throw Error('Kies een revisiemodus.');
  const count = limit === '' || limit === null ? null : Number(limit);
  if (count !== null && (!Number.isSafeInteger(count) || count <= 0)) {
    throw Error('Vul een positief geheel aantal documenten in, of laat de limiet leeg.');
  }
  return {mode, limit: count};
}

export function volume(bytes: string | number | undefined) {
  const count = Number(bytes || 0);
  return count >= 1_000_000_000 ? (count / 1_000_000_000).toFixed(2) + ' GB' : (count / 1_000_000).toFixed(2) + ' MB';
}
