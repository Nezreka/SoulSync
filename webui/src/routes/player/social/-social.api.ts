/**
 * MetaSync Social calls (api/social.py): the locked §7 contract. profile_id
 * is the player profile's id, the same one the shell hands every player page
 * through the /player route context.
 */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

import type {
  BlendResult,
  ProfileSaveBody,
  PublicCard,
  SaveResult,
  SocialOverview,
  SocialView,
} from './-social.types';

import { withRules } from '../-lib/rules';

const MINUTE = 60_000;

export const socialOverviewQuery = (profileId: number) =>
  queryOptions({
    queryKey: ['player', 'social', 'overview', profileId],
    queryFn: () =>
      readJson<SocialOverview>(
        apiClient.get('social/overview', { searchParams: { profile_id: profileId } }),
      ),
    staleTime: 30_000,
    // what friends are playing moves on while the page is open
    refetchInterval: 60_000,
    enabled: profileId > 0,
  });

export const socialViewQuery = (handle: string, profileId: number) =>
  queryOptions({
    queryKey: ['player', 'social', 'view', handle, profileId],
    queryFn: () =>
      readJson<SocialView>(
        apiClient.get(`social/view/${encodeURIComponent(handle)}`, {
          searchParams: { profile_id: profileId },
        }),
      ),
    staleTime: 30_000,
    // what they're playing moves on while you look
    refetchInterval: 60_000,
    enabled: profileId > 0 && handle.length > 0,
    retry: false,
  });

export const socialSearchQuery = (q: string, profileId: number) =>
  queryOptions({
    queryKey: ['player', 'social', 'search', q, profileId],
    queryFn: async () =>
      (
        await readJson<{ results: PublicCard[] }>(
          apiClient.get('social/search', { searchParams: { q, profile_id: profileId } }),
        )
      ).results ?? [],
    staleTime: MINUTE,
    enabled: profileId > 0 && q.trim().length >= 2,
    retry: false,
  });

export const saveSocialProfile = (body: ProfileSaveBody) =>
  withRules(() => readJson<SaveResult>(apiClient.post('social/profile/save', { json: body })));

export const rotateFriendCode = (profileId: number) =>
  readJson<{ ok: boolean; friend_code: string }>(
    apiClient.post('social/profile/rotate-code', { json: { profile_id: profileId } }),
  );

export const deleteSocialProfile = (profileId: number) =>
  readJson<{ ok: boolean }>(
    apiClient.post('social/profile/delete', { json: { profile_id: profileId } }),
  );

export const requestFriend = (
  profileId: number,
  target: { target_handle?: string; target_code?: string },
) =>
  withRules(() =>
    readJson<{ ok: boolean }>(
      apiClient.post('social/friends/request', { json: { profile_id: profileId, ...target } }),
    ),
  );

export const respondFriend = (
  profileId: number,
  friendshipId: string,
  action: 'accept' | 'decline' | 'block',
) =>
  readJson<{ ok: boolean }>(
    apiClient.post('social/friends/respond', {
      json: { profile_id: profileId, friendship_id: friendshipId, action },
    }),
  );

export const removeFriend = (profileId: number, friendshipId: string) =>
  readJson<{ ok: boolean }>(
    apiClient.post('social/friends/remove', {
      json: { profile_id: profileId, friendship_id: friendshipId },
    }),
  );

/** anybody, a friend or not */
export const blockSomebody = (profileId: number, handle: string) =>
  readJson<{ ok: boolean }>(
    apiClient.post('social/friends/block', {
      json: { profile_id: profileId, target_handle: handle },
    }),
  );

/** a friend goes by handle: their card carries no friendship id */
export const unfriend = (profileId: number, handle: string) =>
  readJson<{ ok: boolean }>(
    apiClient.post('social/friends/remove', {
      json: { profile_id: profileId, target_handle: handle },
    }),
  );

export const createBlend = (profileId: number, targetHandle: string) =>
  readJson<BlendResult>(
    apiClient.post('social/blend', {
      json: { profile_id: profileId, target_handle: targetHandle },
      timeout: 120_000,
    }),
  );
