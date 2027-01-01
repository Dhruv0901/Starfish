// Whether this phone shares live searches for review. Off until the shopper turns it on, and only for the notice they saw.
import AsyncStorage from '@react-native-async-storage/async-storage';

export const NOTICE = 'v1'; // change it with the words below, or with how long shared text is kept: everyone is then asked again
export const NOTICE_TEXT =
  'Selected searches and suggested products may be read by authorised reviewers for up to 14 days. Avoid personal details. '
  + 'You can turn this off at any time, which stops sharing from your next search.';
export const SHARING_KEY = 'starfish.evalSharing.v1';
export const SHARING_HEADER = 'X-Starfish-Eval-Opt-In';

/** False unless a readable choice says yes to the current notice. */
export const loadSharing = () => AsyncStorage.getItem(SHARING_KEY).then((notice) => notice === NOTICE, () => false);

/** Whether the choice was stored. */
export const saveSharing = (on: boolean) =>
  AsyncStorage.setItem(SHARING_KEY, on ? NOTICE : 'off').then(() => true, () => false);
