import React, { createContext, useContext, useEffect, useState, useCallback, useRef } from 'react';
import {
  User,
  onAuthStateChanged,
  signInWithEmailAndPassword,
  createUserWithEmailAndPassword,
  updateProfile as updateFirebaseProfile,
  signInWithPopup,
  signOut as firebaseSignOut,
} from 'firebase/auth';
import { auth, googleProvider, initFirebaseAuth } from '@/lib/firebase';
import { apiClient, ApiHttpError, UserProfile } from '@/lib/api/client';
import { UserRole } from '@/lib/auth/roles';
import { TRIAL_STORAGE_KEYS } from '@/lib/trialConfig';

export type ClaimTrialLeadResult =
  | { ok: true }
  | { ok: false; reason: 'no_lead' | 'http_error' | 'network_error' };

interface AuthContextValue {
  user: User | null;
  profile: UserProfile | null;
  profileLoading: boolean;
  profileError: string | null;
  initials: string;
  loading: boolean;
  signInWithEmail: (email: string, pass: string) => Promise<void>;
  signUpWithEmail: (
    email: string,
    pass: string,
    displayName: string,
    role: UserRole
  ) => Promise<UserProfile>;
  signInWithGoogle: () => Promise<void>;
  signOut: () => Promise<void>;
  refreshProfile: () => Promise<UserProfile | null>;
  waitForProfileLoad: (uid?: string) => Promise<void>;
  claimTrialLead: (leadId?: string) => Promise<ClaimTrialLeadResult>;
  setProfile: React.Dispatch<React.SetStateAction<UserProfile | null>>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

const activeClaims = new Map<string, Promise<ClaimTrialLeadResult>>();
const completedClaimLeadIds = new Set<string>();
const PROFILE_LOAD_TIMEOUT_MS = 15_000;

interface ProfileLoadWaiter {
  resolve: () => void;
  reject: (err: Error) => void;
  timer: ReturnType<typeof setTimeout>;
}

function clearTrialStorage(): void {
  try {
    sessionStorage.removeItem(TRIAL_STORAGE_KEYS.leadId);
  } catch {
    // Ignore sessionStorage errors
  }
}

async function claimStoredTrialLead(explicitLeadId?: string): Promise<ClaimTrialLeadResult> {
  let leadId: string | null = explicitLeadId ?? null;
  if (!leadId) {
    try {
      leadId = sessionStorage.getItem(TRIAL_STORAGE_KEYS.leadId);
    } catch {
      return { ok: false, reason: 'no_lead' };
    }
  }
  if (!leadId) {
    return { ok: false, reason: 'no_lead' };
  }
  if (completedClaimLeadIds.has(leadId)) {
    return { ok: true };
  }
  const existing = activeClaims.get(leadId);
  if (existing) {
    return existing;
  }

  const promise = (async (): Promise<ClaimTrialLeadResult> => {
    try {
      await apiClient.claimTrialEnquiry(leadId);
      completedClaimLeadIds.add(leadId);
      clearTrialStorage();
      return { ok: true };
    } catch (err: unknown) {
      // Keep session storage on any failure; a later claim for the same lead is safe because the server keeps the first claim and returns 204.
      if (err instanceof ApiHttpError) {
        return { ok: false, reason: 'http_error' };
      }
      return { ok: false, reason: 'network_error' };
    } finally {
      activeClaims.delete(leadId);
    }
  })();

  activeClaims.set(leadId, promise);
  return promise;
}

export function getInitials(name?: string | null): string {
  if (!name || !name.trim()) return 'U';
  const parts = name.trim().split(/\s+/);
  if (parts.length === 1) {
    return parts[0].substring(0, 2).toUpperCase();
  }
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [profileLoading, setProfileLoading] = useState<boolean>(true);
  const [profileError, setProfileError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const loadedUidRef = useRef<string | null>(null);
  const profileLoadWaitersRef = useRef<Map<string, ProfileLoadWaiter[]>>(new Map());

  const fetchProfile = useCallback(async (firebaseUser: User): Promise<UserProfile> => {
    if (auth.currentUser?.uid === firebaseUser.uid) {
      setProfileLoading(true);
      setProfileError(null);
    }
    try {
      const userProfile = await apiClient.getMe();
      if (auth.currentUser?.uid === firebaseUser.uid) {
        setProfile(userProfile);
        setProfileError(null);
      }
      return userProfile;
    } catch (err: unknown) {
      const message =
        err instanceof Error ? err.message : 'Failed to load user profile.';
      // Fallback to Firebase user info if backend fails momentarily
      const fallback: UserProfile = {
        uid: firebaseUser.uid,
        email: firebaseUser.email || '',
        display_name: firebaseUser.displayName || firebaseUser.email?.split('@')[0] || 'User',
        role: 'facilities_manager',
        is_admin: false,
      };
      if (auth.currentUser?.uid === firebaseUser.uid) {
        setProfileError(message);
        setProfile(fallback);
      }
      return fallback;
    } finally {
      if (auth.currentUser?.uid === firebaseUser.uid) {
        setProfileLoading(false);
      }
    }
  }, []);

  const waitForProfileLoad = useCallback((uid?: string): Promise<void> => {
    const targetUid = uid ?? auth.currentUser?.uid;
    if (!targetUid) {
      return Promise.reject(new Error('No authenticated user.'));
    }
    if (loadedUidRef.current === targetUid) {
      return Promise.resolve();
    }
    return new Promise<void>((resolve, reject) => {
      const waiter: ProfileLoadWaiter = {
        resolve: () => {
          clearTimeout(waiter.timer);
          resolve();
        },
        reject: (err: Error) => {
          clearTimeout(waiter.timer);
          reject(err);
        },
        timer: setTimeout(() => {
          const current = profileLoadWaitersRef.current.get(targetUid);
          if (current) {
            const remaining = current.filter((w) => w !== waiter);
            if (remaining.length > 0) {
              profileLoadWaitersRef.current.set(targetUid, remaining);
            } else {
              profileLoadWaitersRef.current.delete(targetUid);
            }
          }
          reject(new Error('Timed out waiting for profile load.'));
        }, PROFILE_LOAD_TIMEOUT_MS),
      };
      const waiters = profileLoadWaitersRef.current.get(targetUid) ?? [];
      waiters.push(waiter);
      profileLoadWaitersRef.current.set(targetUid, waiters);
    });
  }, []);

  useEffect(() => {
    initFirebaseAuth();

    const unsubscribe = onAuthStateChanged(auth, async (firebaseUser) => {
      setUser(firebaseUser);
      if (firebaseUser) {
        loadedUidRef.current = null;
        setProfileLoading(true);
        setProfileError(null);
        await claimStoredTrialLead();
        if (auth.currentUser?.uid !== firebaseUser.uid) {
          return;
        }
        await fetchProfile(firebaseUser);
        if (auth.currentUser?.uid !== firebaseUser.uid) {
          return;
        }
        loadedUidRef.current = firebaseUser.uid;
        const waiters = profileLoadWaitersRef.current.get(firebaseUser.uid);
        if (waiters) {
          profileLoadWaitersRef.current.delete(firebaseUser.uid);
          waiters.forEach((waiter) => waiter.resolve());
        }
      } else {
        loadedUidRef.current = null;
        setProfile(null);
        setProfileError(null);
        setProfileLoading(false);
        profileLoadWaitersRef.current.forEach((waiters) => {
          waiters.forEach((waiter) =>
            waiter.reject(new Error('Authentication state changed to signed out.'))
          );
        });
        profileLoadWaitersRef.current.clear();
      }
      setLoading(false);
    });

    return () => unsubscribe();
  }, [fetchProfile]);

  const signInWithEmail = async (email: string, pass: string) => {
    await signInWithEmailAndPassword(auth, email, pass);
  };

  const signUpWithEmail = async (
    email: string,
    pass: string,
    displayName: string,
    role: UserRole
  ): Promise<UserProfile> => {
    const normalizedEmail = email.trim().toLowerCase();
    let currentUser = auth.currentUser;
    if (!currentUser || currentUser.email?.toLowerCase() !== normalizedEmail) {
      const cred = await createUserWithEmailAndPassword(auth, normalizedEmail, pass);
      currentUser = cred.user;
    }
    if (displayName && currentUser) {
      await updateFirebaseProfile(currentUser, { displayName });
    }
    if (currentUser) {
      await waitForProfileLoad(currentUser.uid);
    }
    const updated = await apiClient.updateMe({
      display_name: displayName,
      role,
    });
    setProfile(updated);
    return updated;
  };

  const signInWithGoogle = async () => {
    await signInWithPopup(auth, googleProvider);
  };

  const signOut = async () => {
    await firebaseSignOut(auth);
    loadedUidRef.current = null;
    setProfile(null);
    setProfileError(null);
    setProfileLoading(false);
  };

  const refreshProfile = useCallback(async (): Promise<UserProfile | null> => {
    if (auth.currentUser) {
      return await fetchProfile(auth.currentUser);
    }
    return null;
  }, [fetchProfile]);

  const claimTrialLead = useCallback((leadId?: string): Promise<ClaimTrialLeadResult> => {
    return claimStoredTrialLead(leadId);
  }, []);

  const initials = getInitials(profile?.display_name || user?.displayName);

  return (
    <AuthContext.Provider
      value={{
        user,
        profile,
        profileLoading,
        profileError,
        initials,
        loading,
        signInWithEmail,
        signUpWithEmail,
        signInWithGoogle,
        signOut,
        refreshProfile,
        waitForProfileLoad,
        claimTrialLead,
        setProfile,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}

