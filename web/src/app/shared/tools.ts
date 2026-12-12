import {
  lucideStickyNote,
  lucideMail,
  lucideMailOpen,
  lucideSend,
  lucideCalendarX,
  lucideCalendarDays,
  lucideCalendarPlus,
  lucideContact,
  lucideAppWindow,
  lucideCopy,
  lucideFolderInput,
  lucideFolderPlus,
  lucideLaptop,
  lucideLayoutGrid,
  lucideLock,
  lucideMonitorOff,
  lucideMoon,
  lucidePower,
  lucideRocket,
  lucideTrash2,
  lucideVolume2,
  lucideBookmark,
  lucideCalculator,
  lucideClock,
  lucideFilePen,
  lucideFileText,
  lucideFolderOpen,
  lucideGlobe,
  lucideHistory,
  lucideSearch,
  lucideTerminal,
  lucideWrench,
} from '@ng-icons/lucide';

/** Icons for every tool, registered once with provideIcons(). */
export const TOOL_ICONS = {
  lucideStickyNote,
  lucideMail,
  lucideMailOpen,
  lucideSend,
  lucideCalendarX,
  lucideCalendarDays,
  lucideCalendarPlus,
  lucideContact,
  lucideAppWindow,
  lucideCopy,
  lucideFolderInput,
  lucideFolderPlus,
  lucideLaptop,
  lucideLayoutGrid,
  lucideLock,
  lucideMonitorOff,
  lucideMoon,
  lucidePower,
  lucideRocket,
  lucideTrash2,
  lucideVolume2,
  lucideBookmark,
  lucideCalculator,
  lucideClock,
  lucideFilePen,
  lucideFileText,
  lucideFolderOpen,
  lucideGlobe,
  lucideHistory,
  lucideSearch,
  lucideTerminal,
  lucideWrench,
};

interface ToolInfo {
  /** Shown while the tool runs. */
  running: string;
  /** Shown after it finished. */
  done: string;
  icon: keyof typeof TOOL_ICONS;
}

const TOOLS: Record<string, ToolInfo> = {
  web_search: { running: 'Searching the web', done: 'Searched the web', icon: 'lucideSearch' },
  web_fetch: { running: 'Reading a web page', done: 'Read a web page', icon: 'lucideGlobe' },
  read_file: { running: 'Reading a file', done: 'Read a file', icon: 'lucideFileText' },
  list_files: { running: 'Listing files', done: 'Listed files', icon: 'lucideFolderOpen' },
  write_file: { running: 'Writing a file', done: 'Wrote a file', icon: 'lucideFilePen' },
  remember: { running: 'Saving a note', done: 'Saved a note', icon: 'lucideBookmark' },
  search_memory: {
    running: 'Searching earlier conversations',
    done: 'Searched earlier conversations',
    icon: 'lucideHistory',
  },
  calculate: { running: 'Calculating', done: 'Calculated', icon: 'lucideCalculator' },
  get_current_time: { running: 'Checking the time', done: 'Checked the time', icon: 'lucideClock' },
  run_python: { running: 'Running Python', done: 'Ran Python', icon: 'lucideTerminal' },
  calendar_list: {
    running: 'Checking calendars',
    done: 'Checked calendars',
    icon: 'lucideCalendarDays',
  },
  calendar_events: {
    running: 'Reading the calendar',
    done: 'Read the calendar',
    icon: 'lucideCalendarDays',
  },
  calendar_add_event: {
    running: 'Adding an event',
    done: 'Added an event',
    icon: 'lucideCalendarPlus',
  },
  calendar_delete_event: {
    running: 'Deleting an event',
    done: 'Deleted an event',
    icon: 'lucideCalendarX',
  },
  mail_list: { running: 'Checking email', done: 'Checked email', icon: 'lucideMail' },
  mail_read: { running: 'Reading an email', done: 'Read an email', icon: 'lucideMailOpen' },
  mail_send: { running: 'Sending an email', done: 'Sent an email', icon: 'lucideSend' },
  apple_notes_search: {
    running: 'Searching Notes',
    done: 'Searched Notes',
    icon: 'lucideStickyNote',
  },
  apple_notes_read: { running: 'Reading a note', done: 'Read a note', icon: 'lucideStickyNote' },
  apple_notes_create: {
    running: 'Creating a note',
    done: 'Created a note',
    icon: 'lucideStickyNote',
  },
  apple_notes_append: {
    running: 'Adding to a note',
    done: 'Added to a note',
    icon: 'lucideStickyNote',
  },
  contacts_search: {
    running: 'Looking up contacts',
    done: 'Looked up contacts',
    icon: 'lucideContact',
  },
  mac_list_apps: { running: 'Checking apps', done: 'Checked apps', icon: 'lucideAppWindow' },
  mac_open_app: { running: 'Opening an app', done: 'Opened an app', icon: 'lucideRocket' },
  mac_quit_app: { running: 'Quitting an app', done: 'Quit an app', icon: 'lucidePower' },
  mac_list_folder: {
    running: 'Looking in a folder',
    done: 'Looked in a folder',
    icon: 'lucideFolderOpen',
  },
  mac_find_files: { running: 'Finding files', done: 'Found files', icon: 'lucideSearch' },
  mac_read_file: {
    running: 'Reading a file on the Mac',
    done: 'Read a file on the Mac',
    icon: 'lucideFileText',
  },
  mac_create_folder: {
    running: 'Creating a folder',
    done: 'Created a folder',
    icon: 'lucideFolderPlus',
  },
  mac_move: { running: 'Moving a file', done: 'Moved a file', icon: 'lucideFolderInput' },
  mac_copy: { running: 'Copying a file', done: 'Copied a file', icon: 'lucideCopy' },
  mac_trash: { running: 'Moving to the Trash', done: 'Moved to the Trash', icon: 'lucideTrash2' },
  mac_list_windows: {
    running: 'Checking windows',
    done: 'Checked windows',
    icon: 'lucideAppWindow',
  },
  mac_arrange_window: {
    running: 'Arranging a window',
    done: 'Arranged a window',
    icon: 'lucideLayoutGrid',
  },
  mac_status: { running: 'Checking the Mac', done: 'Checked the Mac', icon: 'lucideLaptop' },
  mac_set_volume: {
    running: 'Changing the volume',
    done: 'Changed the volume',
    icon: 'lucideVolume2',
  },
  mac_set_dark_mode: {
    running: 'Changing the appearance',
    done: 'Changed the appearance',
    icon: 'lucideMoon',
  },
  mac_lock_screen: { running: 'Locking the screen', done: 'Locked the screen', icon: 'lucideLock' },
  mac_sleep_display: {
    running: 'Turning the display off',
    done: 'Turned the display off',
    icon: 'lucideMonitorOff',
  },
};

export function toolInfo(name: string): ToolInfo {
  return TOOLS[name] ?? { running: `Using ${name}`, done: `Used ${name}`, icon: 'lucideWrench' };
}
