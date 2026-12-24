import { useSyncExternalStore } from 'react'
import { getSession, onSession } from './api'
import type { Role } from './types'

const RANK: Record<Role, number> = { staff: 1, manager: 2, admin: 3, owner: 4 }
export function useSession() {
  const s = useSyncExternalStore(onSession, getSession)!
  return { ...s, can: (role: Role) => RANK[s.user.role] >= RANK[role] }
}
export const useSignedIn = () => useSyncExternalStore(onSession, () => !!getSession())
