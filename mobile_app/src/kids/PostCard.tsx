import { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Alert, Animated, Easing, Image as RNImage, Modal, Pressable, StyleSheet, Text, View } from 'react-native';
import { Image } from 'expo-image';
import { Feather } from '@expo/vector-icons';
import type { InfiniteData } from '@tanstack/react-query';
import type { FeedItem, FeedPage } from '../api/kidsFeed';
import { useAuth } from '../auth/AuthProvider';
import { queryClient } from '../query/client';
import { invalidateSocialCaches, kidsKeys } from '../query/keys';
import { deletePost, toggleCuratedLike, toggleCuratedSave, toggleLike, toggleSave } from '../api/kidsSocial';
import { engagementTarget, isPubliclyVisible, socialPostTarget } from './social';
import { VideoMedia } from './VideoMedia';
import { Avatar, StoryRing } from '../ui/social';
import { colors, radius, spacing, type } from '../ui/tokens';
import { IgIcon } from '../components/IgIcon';
import { clampAspectRatio, parseAspectRatio } from '../video/types';

const FALLBACK_MEDIA_HEIGHT = 300;

/**
 * Aspect ratio for a remote image: prefer the server's aspect_ratio tag when
 * present, otherwise measure the real asset with Image.getSize (no invented
 * dimensions). Returns null while unresolved so callers can show a placeholder.
 */
function useRemoteAspect(uri: string | null | undefined, hint?: string | null): number | null {
  const hintRatio = parseAspectRatio(hint);
  const [measured, setMeasured] = useState<number | null>(null);
  useEffect(() => {
    setMeasured(null);
    if (!uri) return;
    let cancelled = false;
    RNImage.getSize(
      uri,
      (w, h) => {
        if (!cancelled && w > 0 && h > 0) setMeasured(clampAspectRatio(w / h));
      },
      () => {
        // Measurement failure is non-fatal: the caller falls back gracefully.
      },
    );
    return () => {
      cancelled = true;
    };
  }, [uri]);
  return measured ?? hintRatio;
}

/** Image with placeholder, measured aspect ratio, and a retryable error state. */
function FeedImage({ uri, aspectHint, label }: { uri: string; aspectHint?: string | null; label: string }) {
  const [failed, setFailed] = useState(false);
  const [ready, setReady] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [measured, setMeasured] = useState<number | null>(null);
  const aspect = measured ?? parseAspectRatio(aspectHint);

  useEffect(() => {
    setFailed(false);
    setReady(false);
    setMeasured(null);
  }, [uri]);

  // Warm the disk/memory cache so taps into detail views paint instantly.
  useEffect(() => {
    void Image.prefetch(uri).catch(() => {});
  }, [uri]);

  return (
    <View style={[styles.mediaBox, aspect ? { aspectRatio: aspect } : { height: FALLBACK_MEDIA_HEIGHT }]}>
      {!failed ? (
        <Image
          key={`${uri}#${attempt}`}
          source={{ uri }}
          style={StyleSheet.absoluteFill}
          contentFit="cover"
          cachePolicy="memory-disk"
          accessibilityLabel={label}
          onLoad={(e) => {
            setReady(true);
            setFailed(false);
            const src = e.source;
            if (src?.width > 0 && src?.height > 0) {
              setMeasured(clampAspectRatio(src.width / src.height));
            }
          }}
          onError={() => setFailed(true)}
        />
      ) : null}
      {!ready && !failed ? (
        <View style={styles.mediaPlaceholder} pointerEvents="none">
          <ActivityIndicator size="small" color={colors.muted} />
        </View>
      ) : null}
      {failed ? (
        <View style={styles.mediaFallback}>
          <Feather name="image" size={28} color={colors.muted} />
          <Text style={styles.mediaFallbackText}>Couldn't load this image.</Text>
          <Pressable
            style={styles.mediaRetry}
            accessibilityRole="button"
            accessibilityLabel="Retry loading image"
            onPress={() => {
              setAttempt((a) => a + 1);
              setFailed(false);
            }}
          >
            <Feather name="refresh-cw" size={14} color="#FFFFFF" />
            <Text style={styles.mediaRetryText}>Retry</Text>
          </Pressable>
        </View>
      ) : null}
    </View>
  );
}

/** Kit-style uppercase timestamp ("2 HOURS AGO"). Presentational only. */
function longAgo(value?: string): string {
  if (!value) return '';
  const t = Date.parse(value);
  if (Number.isNaN(t)) return '';
  const s = Math.max(0, Math.floor((Date.now() - t) / 1000));
  if (s < 60) return 'JUST NOW';
  const m = Math.floor(s / 60);
  if (m < 60) return m === 1 ? '1 MINUTE AGO' : `${m} MINUTES AGO`;
  const h = Math.floor(m / 60);
  if (h < 24) return h === 1 ? '1 HOUR AGO' : `${h} HOURS AGO`;
  const d = Math.floor(h / 24);
  return d === 1 ? '1 DAY AGO' : `${d} DAYS AGO`;
}

export function PostCard({
  item,
  onOpen,
  onProfile,
  onNotInterested,
  onControlledShare,
  onDeleted,
  hasStory = false,
  inlineVideoPlayback = false,
  videoActive = false,
}: {
  item: FeedItem;
  onOpen?: () => void;
  onProfile?: () => void;
  onNotInterested?: () => void;
  /** Opens LittleMuse's approved-friend recipient flow for SOCIAL content. */
  onControlledShare?: () => void;
  /** Fired after the server confirms the delete so parents can drop the card locally. */
  onDeleted?: (postId: number) => void;
  hasStory?: boolean;
  inlineVideoPlayback?: boolean;
  videoActive?: boolean;
}) {
  const { session } = useAuth();
  const isVideo = item.media_type?.toUpperCase() === 'VIDEO';
  // Hook runs unconditionally; the visibility gate below only affects rendering.
  const posterAspect = useRemoteAspect(isVideo ? item.poster_url : undefined, item.aspect_ratio);
  const [menuOpen, setMenuOpen] = useState(false);
  const [captionExpanded, setCaptionExpanded] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  // Per-post in-flight guard: rapid double-taps on like/save used to fire
  // duplicate toggle requests (double optimistic flips, out-of-order server
  // replies). Keys are action-scoped so a like in flight never blocks a save.
  const toggleBusyRef = useRef<Set<string>>(new Set());
  // Instagram-style double-tap to like. Two taps within DOUBLE_TAP_MS on the
  // media like the post and play a big-heart burst; a lone tap still opens
  // the post detail after a short delay so the second tap can cancel it.
  const DOUBLE_TAP_MS = 300;
  const lastTapRef = useRef(0);
  const openTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const burstAnim = useRef(new Animated.Value(0)).current;
  const burstAnimRef = useRef<Animated.CompositeAnimation | null>(null);
  const [burstVisible, setBurstVisible] = useState(false);
  useEffect(
    () => () => {
      if (openTimerRef.current) clearTimeout(openTimerRef.current);
      burstAnimRef.current?.stop();
    },
    [],
  );
  if (!isPubliclyVisible(item)) return null;
  const socialTarget = socialPostTarget(item);
  const engagement = engagementTarget(item);
  const previewUrl = isVideo ? item.poster_url : item.media_url;
  // Delete is offered only for the viewer's own social posts (the server
  // re-checks ownership; curated/learn items have no target and no owner).
  const isOwn = socialTarget != null && session?.user?.user_id != null && item.child_id === session.user.user_id;

  function confirmDelete() {
    setMenuOpen(false);
    Alert.alert(
      'Delete this post?',
      'It will be removed for everyone and cannot be undone.',
      [
        { text: 'Cancel', style: 'cancel' },
        { text: 'Delete', style: 'destructive', onPress: () => void doDelete() },
      ],
    );
  }

  async function doDelete() {
    if (!session || !socialTarget || deleteBusy) return;
    setDeleteBusy(true);
    setDeleteError('');
    try {
      await deletePost(session.token, socialTarget.postId);
      await invalidateSocialCaches([socialTarget.postId]);
      onDeleted?.(socialTarget.postId);
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : 'Could not delete this post. Try again.');
    } finally {
      setDeleteBusy(false);
    }
  }

  function fireHeartBurst() {
    setBurstVisible(true);
    burstAnim.setValue(0);
    burstAnimRef.current?.stop();
    burstAnimRef.current = Animated.timing(burstAnim, {
      toValue: 1,
      duration: 800,
      easing: Easing.out(Easing.quad),
      useNativeDriver: true,
    });
    burstAnimRef.current.start(({ finished }) => {
      if (finished) setBurstVisible(false);
    });
  }

  function handleMediaPress(openOnSingleTap: boolean) {
    const now = Date.now();
    const delta = now - lastTapRef.current;
    // Both SOCIAL and CURATED items are source-aware like targets.
    if (engagement && delta > 0 && delta < DOUBLE_TAP_MS) {
      // Double tap: cancel the pending single-tap open, burst, and like.
      lastTapRef.current = 0;
      if (openTimerRef.current) {
        clearTimeout(openTimerRef.current);
        openTimerRef.current = null;
      }
      fireHeartBurst();
      if (!item.viewer_liked) void onLike();
      return;
    }
    lastTapRef.current = now;
    if (!openOnSingleTap || !onOpen) return;
    if (openTimerRef.current) clearTimeout(openTimerRef.current);
    openTimerRef.current = setTimeout(() => {
      openTimerRef.current = null;
      onOpen();
    }, DOUBLE_TAP_MS);
  }

  const burstAnimatedStyle = {
    opacity: burstAnim.interpolate({ inputRange: [0, 0.25, 1], outputRange: [0, 1, 0] }),
    transform: [
      { scale: burstAnim.interpolate({ inputRange: [0, 0.3, 1], outputRange: [0.2, 1.15, 1] }) },
    ],
  };

  function renderHeartBurst() {
    if (!burstVisible) return null;
    return (
      <Animated.View pointerEvents="none" style={[styles.burst, burstAnimatedStyle]}>
        <IgIcon name="heart-filled" size={88} color="#FFFFFF" />
      </Animated.View>
    );
  }

  async function onLike() {
    if (!session || !engagement) return;
    const { sourceType, sourceId } = engagement;
    const busyKey = `${sourceType}:${sourceId}:like`;
    if (toggleBusyRef.current.has(busyKey)) return;
    toggleBusyRef.current.add(busyKey);
    const matches = (post: FeedItem) =>
      post.source_type === sourceType && Number(post.source_id ?? post.post_id) === sourceId;
    const update = (old: InfiniteData<FeedPage> | undefined, liked: boolean, likes: number) => old ? ({
      ...old,
      pages: old.pages.map((page) => ({
        ...page,
        items: page.items.map((post) => matches(post) ? { ...post, viewer_liked: liked, likes } : post),
      })),
    }) : old;
    try {
      const optimisticLiked = !item.viewer_liked;
      const optimisticLikes = Math.max(0, (item.likes ?? 0) + (item.viewer_liked ? -1 : 1));
      queryClient.setQueriesData<InfiniteData<FeedPage>>({ queryKey: kidsKeys.feed }, (old) => update(old, optimisticLiked, optimisticLikes));
      queryClient.setQueriesData<InfiniteData<FeedPage>>({ queryKey: kidsKeys.reels }, (old) => update(old, optimisticLiked, optimisticLikes));
      const result = sourceType === 'CURATED'
        ? await toggleCuratedLike(session.token, sourceId)
        : await toggleLike(session.token, sourceId);
      queryClient.setQueriesData<InfiniteData<FeedPage>>({ queryKey: kidsKeys.feed }, (old) => update(old, result.liked, result.likes));
      queryClient.setQueriesData<InfiniteData<FeedPage>>({ queryKey: kidsKeys.reels }, (old) => update(old, result.liked, result.likes));
      if (sourceType === 'SOCIAL') await invalidateSocialCaches([sourceId]);
    } catch {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: kidsKeys.feed }),
        queryClient.invalidateQueries({ queryKey: kidsKeys.reels }),
      ]);
    } finally {
      toggleBusyRef.current.delete(busyKey);
    }
  }

  async function onSave() {
    if (!session || !engagement) return;
    const { sourceType, sourceId } = engagement;
    const busyKey = `${sourceType}:${sourceId}:save`;
    if (toggleBusyRef.current.has(busyKey)) return;
    toggleBusyRef.current.add(busyKey);
    const matches = (post: FeedItem) =>
      post.source_type === sourceType && Number(post.source_id ?? post.post_id) === sourceId;
    const update = (old: InfiniteData<FeedPage> | undefined, saved: boolean) => old ? ({
      ...old,
      pages: old.pages.map((page) => ({
        ...page,
        items: page.items.map((post) => matches(post) ? { ...post, viewer_saved: saved } : post),
      })),
    }) : old;
    try {
      const optimisticSaved = !item.viewer_saved;
      queryClient.setQueriesData<InfiniteData<FeedPage>>({ queryKey: kidsKeys.feed }, (old) => update(old, optimisticSaved));
      queryClient.setQueriesData<InfiniteData<FeedPage>>({ queryKey: kidsKeys.reels }, (old) => update(old, optimisticSaved));
      const result = sourceType === 'CURATED'
        ? await toggleCuratedSave(session.token, sourceId)
        : await toggleSave(session.token, sourceId);
      queryClient.setQueriesData<InfiniteData<FeedPage>>({ queryKey: kidsKeys.feed }, (old) => update(old, result.saved));
      queryClient.setQueriesData<InfiniteData<FeedPage>>({ queryKey: kidsKeys.reels }, (old) => update(old, result.saved));
      if (sourceType === 'SOCIAL') await invalidateSocialCaches([sourceId]);
    } catch {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: kidsKeys.feed }),
        queryClient.invalidateQueries({ queryKey: kidsKeys.reels }),
      ]);
    } finally {
      toggleBusyRef.current.delete(busyKey);
    }
  }

  async function onShare() {
    if (!session || !engagement) return;
    const { sourceType } = engagement;
    if (sourceType === 'SOCIAL') {
      if (onControlledShare) onControlledShare();
      else Alert.alert('Sharing is protected', 'Open this post to send it only to an approved LittleMuse friend.');
      return;
    }
    // Curated content cannot leave the app: show the boundary notice without
    // recording a share, since no share actually happened.
    Alert.alert(
      'Sharing stays inside LittleMuse',
      'Curated learning content cannot be sent through unrestricted external apps from a child account. You can save it and revisit it safely here.',
    );
  }

  return (
    <View style={styles.card}>
      <View style={styles.row}>
        <Pressable onPress={onProfile} disabled={!onProfile} style={styles.profileRow}>
          {hasStory ? (
            <StoryRing size={52} seen={false}>
              <Avatar uri={item.avatar_url} name={item.full_name} size={40} />
            </StoryRing>
          ) : (
            <Avatar uri={item.avatar_url} name={item.full_name} size={40} />
          )}
          <View style={styles.meta}>
            <Text style={styles.name}>{item.full_name ?? 'Friend'}</Text>
            {item.content_category ? (
              <Text style={styles.subtitle}>{item.content_category}</Text>
            ) : null}
          </View>
        </Pressable>
        {isOwn ? (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Post options"
            onPress={() => {
              setDeleteError('');
              setMenuOpen(true);
            }}
            hitSlop={8}
            style={styles.dismiss}
          >
            <IgIcon name="more-horizontal" size={20} color={colors.muted} />
          </Pressable>
        ) : null}
      </View>
      {deleteError ? <Text style={styles.deleteError}>{deleteError}</Text> : null}
      {(isVideo || previewUrl) ? (
        <View style={styles.mediaWrap}>
          {isVideo ? (
        inlineVideoPlayback && videoActive && item.media_url ? (
          <Pressable onPress={() => handleMediaPress(false)} style={styles.inlineVideo} accessibilityRole="button" accessibilityLabel="Video playing">
            <VideoMedia
              source={item.media_url}
              posterUrl={item.poster_url}
              active={videoActive}
              height={FALLBACK_MEDIA_HEIGHT}
              aspectRatio={posterAspect ?? undefined}
              nativeControls={false}
              loop
            />
            {renderHeartBurst()}
          </Pressable>
        ) : previewUrl ? (
          <Pressable onPress={() => handleMediaPress(true)} disabled={!onOpen && !socialTarget} style={styles.videoPoster}>
            <FeedImage uri={previewUrl} aspectHint={item.aspect_ratio} label="Video preview" />
            <View style={styles.playBadge} pointerEvents="none">
              <Feather name="play" size={24} color="#FFFFFF" />
            </View>
            {renderHeartBurst()}
          </Pressable>
        ) : (
          <Pressable onPress={onOpen} disabled={!onOpen && !socialTarget} style={[styles.mediaBox, { height: FALLBACK_MEDIA_HEIGHT }]}>
            <Text style={styles.videoLabel}>{item.media_url ? 'Open video' : 'Video unavailable'}</Text>
          </Pressable>
        )
      ) : previewUrl ? (
        <Pressable onPress={() => handleMediaPress(true)} disabled={!onOpen && !socialTarget} style={styles.mediaTouch}>
          <FeedImage uri={previewUrl} aspectHint={item.aspect_ratio} label="Post image" />
          {renderHeartBurst()}
        </Pressable>
      ) : null}
          {item.is_safe ? (
            <View style={styles.safePill} pointerEvents="none">
              <Feather name="shield" size={11} color="#34D399" />
              <Text style={styles.safePillText}>Sentinel Safe</Text>
            </View>
          ) : null}
        </View>
      ) : null}
      {engagement ? (
        <View>
          <View style={styles.actions}>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={item.viewer_liked ? 'Unlike post' : 'Like post'}
              onPress={() => void onLike()}
              style={styles.action}
              hitSlop={6}
            >
              {item.viewer_liked ? (
                <IgIcon name="heart-filled" size={26} color="#FF3040" />
              ) : (
                <IgIcon name="heart" size={26} color={colors.ink} />
              )}
            </Pressable>
            {socialTarget && item.comments_enabled !== false ? (
              <Pressable
                accessibilityRole="button"
                accessibilityLabel="Comments"
                onPress={onOpen}
                style={styles.action}
                hitSlop={6}
              >
                <IgIcon name="comment" size={26} color={colors.ink} />
              </Pressable>
            ) : null}
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Share post"
              onPress={() => void onShare()}
              style={styles.action}
              hitSlop={6}
            >
              <IgIcon name="send" size={26} color={colors.ink} />
            </Pressable>
            <View style={styles.flex} />
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={item.viewer_saved ? 'Unsave post' : 'Save post'}
              onPress={() => void onSave()}
              style={styles.action}
              hitSlop={6}
            >
              {item.viewer_saved ? (
                <IgIcon name="bookmark-filled" size={26} color={colors.ink} />
              ) : (
                <IgIcon name="bookmark" size={26} color={colors.ink} />
              )}
            </Pressable>
          </View>
          <Text style={styles.likeCount}>{item.likes ?? 0} likes</Text>
        </View>
      ) : null}
      {(item.title || item.caption) ? (
        <Pressable
          onPress={() => setCaptionExpanded((v) => !v)}
          accessibilityRole="button"
          accessibilityLabel={captionExpanded ? 'Collapse caption' : 'Expand caption'}
        >
          <Text style={styles.caption} numberOfLines={captionExpanded ? undefined : 2}>
            <Text style={styles.captionUser}>{item.full_name ?? 'Friend'}</Text>
            {'  '}
            {item.title && item.caption && !item.caption.startsWith(item.title)
              ? `${item.title}\n${item.caption}`
              : (item.caption || item.title)}
          </Text>
          {!captionExpanded && ((item.caption?.length ?? 0) > 80 || Boolean(item.caption?.includes('\n')) || Boolean(item.caption?.includes('#'))) ? (
            <Text style={styles.seeMore}>see more</Text>
          ) : null}
        </Pressable>
      ) : null}
      {engagement && socialTarget && item.comments_enabled !== false ? (
        <Pressable
          onPress={onOpen}
          accessibilityRole="button"
          accessibilityLabel={
            typeof item.comments_count === 'number' && item.comments_count > 0
              ? `View ${item.comments_count} comments`
              : 'Add a comment'
          }
        >
          <Text style={styles.commentCount}>
            {typeof item.comments_count === 'number' && item.comments_count > 0
              ? `View all ${item.comments_count} comments`
              : 'Add a comment...'}
          </Text>
        </Pressable>
      ) : null}
      {longAgo(item.created_at) ? (
        <Text style={styles.timestamp}>{longAgo(item.created_at)}</Text>
      ) : null}
      <Modal visible={menuOpen} transparent animationType="slide" onRequestClose={() => setMenuOpen(false)}>
        <Pressable style={styles.sheetBackdrop} onPress={() => setMenuOpen(false)}>
          <View style={styles.sheet} onStartShouldSetResponder={() => true}>
            <Text style={styles.sheetTitle}>Post options</Text>
            <Pressable
              style={styles.sheetDanger}
              accessibilityRole="button"
              accessibilityLabel="Delete post"
              disabled={deleteBusy}
              onPress={confirmDelete}
            >
              <Feather name="trash-2" size={18} color={colors.danger} />
              <Text style={styles.sheetDangerText}>{deleteBusy ? 'Deleting…' : 'Delete post'}</Text>
            </Pressable>
            <Pressable
              style={styles.sheetCancel}
              accessibilityRole="button"
              accessibilityLabel="Close options"
              onPress={() => setMenuOpen(false)}
            >
              <Text style={styles.sheetCancelText}>Cancel</Text>
            </Pressable>
          </View>
        </Pressable>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  card: { backgroundColor: colors.surface, borderBottomWidth: 1, borderBottomColor: colors.line, paddingBottom: spacing.md, marginBottom: spacing.sm },
  row: { flexDirection: 'row', alignItems: 'center', gap: 6, paddingHorizontal: spacing.md },
  profileRow: { flex: 1, flexDirection: 'row', alignItems: 'center', gap: 10 },
  meta: { flex: 1 },
  name: { fontWeight: '800', color: colors.ink, fontSize: type.body },
  subtitle: { color: colors.muted, fontSize: type.caption, marginTop: 1 },
  timestamp: { color: colors.muted, fontSize: 10, fontWeight: '600', letterSpacing: 0.4, paddingHorizontal: spacing.md, marginTop: 6 },
  mediaWrap: { position: 'relative' },
  safePill: {
    position: 'absolute',
    left: 12,
    bottom: 10,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    backgroundColor: 'rgba(0,0,0,0.55)',
    borderRadius: 999,
    paddingHorizontal: 10,
    paddingVertical: 6,
  },
  safePillText: { color: '#FFFFFF', fontSize: 11, fontWeight: '800' },
  title: { marginTop: 8, color: colors.ink, fontSize: type.body, fontWeight: '800', paddingHorizontal: spacing.md },
  caption: { marginTop: 6, color: colors.ink, fontSize: type.body, lineHeight: 20, paddingHorizontal: spacing.md },
  captionUser: { fontWeight: '800' },
  seeMore: { color: colors.muted, fontSize: type.caption, fontWeight: '700', paddingHorizontal: spacing.md, marginTop: 2 },
  burst: { ...StyleSheet.absoluteFill, alignItems: 'center', justifyContent: 'center' },
  burstHeart: { textShadowColor: 'rgba(0,0,0,0.45)', textShadowOffset: { width: 0, height: 2 }, textShadowRadius: 10 },
  mediaTouch: { position: 'relative' },
  mediaBox: { marginTop: 10, width: '100%', backgroundColor: colors.line, overflow: 'hidden' },
  mediaPlaceholder: { ...StyleSheet.absoluteFill, alignItems: 'center', justifyContent: 'center' },
  mediaFallback: { ...StyleSheet.absoluteFill, alignItems: 'center', justifyContent: 'center', gap: 8, padding: spacing.md },
  mediaFallbackText: { color: colors.muted, fontWeight: '700', fontSize: 13 },
  mediaRetry: { flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: colors.brand, paddingHorizontal: 16, paddingVertical: 8, borderRadius: 18 },
  mediaRetryText: { color: '#FFFFFF', fontWeight: '700', fontSize: 13 },
  videoLabel: { margin: 'auto', color: colors.muted, fontWeight: '700' },
  inlineVideo: { marginTop: 10, width: '100%', backgroundColor: colors.ink, overflow: 'hidden' },
  videoPoster: { position: 'relative' },
  playBadge: { position: 'absolute', left: '50%', top: '50%', marginLeft: -24, marginTop: -24, width: 48, height: 48, borderRadius: 24, backgroundColor: 'rgba(0,0,0,0.55)', alignItems: 'center', justifyContent: 'center' },
  actions: { flexDirection: 'row', alignItems: 'center', gap: 16, marginTop: 8, paddingHorizontal: spacing.md },
  action: { paddingVertical: 5 },
  actionText: { color: colors.brandDark, fontWeight: '700' },
  likeCount: { color: colors.ink, fontSize: type.body, fontWeight: '700', paddingHorizontal: spacing.md, marginTop: 8 },
  commentCount: { color: colors.muted, fontSize: type.body, fontWeight: '700', paddingHorizontal: spacing.md, marginTop: 4, paddingVertical: 4 },
  flex: { flex: 1 },
  dismiss: { padding: 6 },
  deleteError: { color: colors.danger, fontWeight: '700', fontSize: 13, paddingHorizontal: spacing.md, marginTop: 6 },
  sheetBackdrop: { flex: 1, justifyContent: 'flex-end', backgroundColor: 'rgba(0,0,0,0.45)' },
  sheet: {
    backgroundColor: colors.surface,
    borderTopLeftRadius: 18,
    borderTopRightRadius: 18,
    padding: spacing.md,
    gap: 10,
  },
  sheetTitle: { color: colors.ink, fontSize: 16, fontWeight: '800', marginBottom: 4 },
  sheetDanger: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingVertical: 12,
    paddingHorizontal: 8,
    borderRadius: 10,
  },
  sheetDangerText: { color: colors.danger, fontWeight: '800', fontSize: 15 },
  sheetCancel: { alignItems: 'center', paddingVertical: 12, borderRadius: 10, backgroundColor: '#F3F4F6' },
  sheetCancelText: { color: colors.ink, fontWeight: '700', fontSize: 15 },
  icon: { color: colors.ink, fontSize: 24, lineHeight: 24 },
  liked: { color: colors.danger },
});
