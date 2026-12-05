import type { NativeStackScreenProps } from '@react-navigation/native-stack';

export type AuthStackParamList = {
  Welcome: undefined;
  Login: undefined;
  ForgotPassword: undefined;
  ResetPassword: { resetToken?: string; userId?: number; maskedEmail?: string; message?: string };
  ParentRegister: undefined;
  OtpVerify: { pendingToken: string; emailSent?: boolean; devCode?: string };
};

export type ChildStackParamList = {
  Quiz: { returnTo?: string; autoStart?: boolean } | undefined;
  KidsTabs: { tab?: string; initialKind?: 'post' | 'reel' | 'story' } | undefined;
  FeedTab: undefined;
  DiscoverTab: undefined;
  CreateTab: undefined;
  ReelsTab: undefined;
  ProfileTab: undefined;
  Stories: { initialStoryId?: number; initialChildId?: number } | undefined;
  NotificationsTab: undefined;
  Conversations: undefined;
  Chat: { peerId: number; postId?: number };
  CreatorChat: { creatorId: number; displayName: string; vertical?: string };
  ChatDetails: { peerId: number };
  NewMessage: undefined;
  SavedContent: undefined;
  EditProfile: undefined;
  Connections: { mode?: 'followers' | 'following' } | undefined;
  PostDetail: { postId: number; openShare?: boolean };
  MyControls: undefined;
  MyActivity: undefined;
  OtherProfile: { targetId: number };
  ProcessingStatus: { postId: number };
};

export type ParentStackParamList = {
  ParentHome: undefined;
  Children: undefined;
  ChildSummary: { childId: number };
  CreateChild: undefined;
  ParentSafety: undefined;
  ParentReview: { eventId: number };
  ScreenTime: { childId?: number } | undefined;
  ParentControls: { childId?: number } | undefined;
  FollowRequests: undefined;
  ParentActivity: { childId?: number } | undefined;
  ParentNotifications: undefined;
  ParentSettings: undefined;
};

export type AdminStackParamList = {
  AdminHome: undefined;
  AdminReviews: undefined;
  AdminReview: { eventId: number };
  AdminUsers: undefined;
  AdminAudit: undefined;
};

export type AuthScreenProps<Route extends keyof AuthStackParamList> = NativeStackScreenProps<AuthStackParamList, Route>;
export type ChildScreenProps<Route extends keyof ChildStackParamList> = NativeStackScreenProps<ChildStackParamList, Route>;
export type ParentScreenProps<Route extends keyof ParentStackParamList> = NativeStackScreenProps<ParentStackParamList, Route>;
export type AdminScreenProps<Route extends keyof AdminStackParamList> = NativeStackScreenProps<AdminStackParamList, Route>;
