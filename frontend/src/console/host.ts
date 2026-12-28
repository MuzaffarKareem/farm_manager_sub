/** The operator's console lives on the platform address only (SRS 19.1). Farm addresses never
 *  load it; the platform address never loads a farm's screens. */
const configured = (import.meta.env.VITE_PLATFORM_HOSTS as string | undefined) ?? "platform.localhost";

export function platformHosts(): string[] {
  return configured.split(",").map((h) => h.trim().toLowerCase()).filter(Boolean);
}

export function isPlatformHost(hostname: string): boolean {
  return platformHosts().includes(hostname.toLowerCase());
}
