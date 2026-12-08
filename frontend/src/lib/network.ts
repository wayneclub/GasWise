interface ConnectionInfo {
  saveData?: boolean
  effectiveType?: string
  downlink?: number
  rtt?: number
}

/** Optional browser hints; unavailable browsers retain the normal search experience. */
export function constrainedConnection(connection: ConnectionInfo | undefined = (navigator as Navigator & { connection?: ConnectionInfo }).connection): boolean {
  return !!connection && (connection.saveData === true || ['slow-2g', '2g', '3g'].includes(connection.effectiveType ?? '') ||
    (connection.downlink != null && connection.downlink < 1.5) || (connection.rtt != null && connection.rtt > 300))
}
