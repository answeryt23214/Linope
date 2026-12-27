export interface DesktopApp {
  id: string;
  name: string;
  builtin: boolean;
  enabled: boolean;
}

export function mergeCatalog(builtin: DesktopApp[], dynamic: DesktopApp[]): DesktopApp[] {
  const seen = new Set(builtin.map((app) => app.id));
  return [...builtin, ...dynamic.filter((app) => !seen.has(app.id) && app.enabled)];
}
