export const automaticUpdatesEnabled: boolean = false;

export function memoryVersionTitle(version?: string, enhanced = true): string {
  if (!enhanced) return version ? 'MaaPetit ' + version : 'MaaPetit';
  return version ? `MaaPetit ${version} - Memory Version` : 'MaaPetit - Memory Version';
}
