/** A toolhead (u1.describe_toolheads). loaded: a named filament; unnamed: filament nobody has named (its record says NONE). */
export interface Head { loaded: boolean; unnamed?: boolean; type: string; vendor: string; sub_type: string; colour: string; colours?: string[]; official?: boolean;
  /** colours drawn as a gradient (filament_color_multi mode 1), else as segments */ gradient?: boolean;
  /** standard | high_flow; '' when the firmware doesn't say (before 1.6.0). */ nozzle?: string }
export interface Heater { temp: number | null; target: number | null; active?: boolean; picked?: boolean; /** pressure advance now */ pa?: number | null }
export interface Tag { vendor?: string; manufacturer?: string; type?: string; sub_type?: string; uid?: string; official?: boolean;
  hotend_min?: number; hotend_max?: number; bed_temp?: number; sku?: string }
/** A stepper driver (u1.driver_states): temp and state are null while its motor is off. */
export interface Driver { name: string; temp: number | null; state: 'ok' | 'otpw' | 'ot' | null }
export interface StandbyStatus { allowed: boolean; head: number | null; token: string; cool: boolean | null; outputs_off?: boolean; reason: 'busy' | 'recovery' | 'unknown' | 'readonly' | '';
  /** Settings offer the corner move (standby_corner) and X/Y homing is readable; each run still asks */ corner?: boolean;
  /** X or Y is not homed: the corner move can home them after its own confirmation (#304) */ corner_home?: boolean }
export interface Status {
  standby?: StandbyStatus | null;
  /** halted: Klipper stopped (webhooks shutdown or error, u1.summarize); only a firmware restart brings it back */
  state: string; halted?: boolean; message?: string; filename?: string; job_id?: string; progress?: number; layer?: number; total_layers?: number;
  print_duration?: number; total_duration?: number; left?: number | null; extruders: Heater[]; bed: Heater; heads: Head[];
  /** every head's filament record was in the read (u1.summarize); a partial read is no toolhead change */
  heads_read?: boolean;
  rfid?: (Tag | null)[]; options?: Record<string, boolean>; features?: string[]; purifier?: { fitted?: boolean; mode?: string | number; recirculating?: boolean; exhaust?: number | null; inner?: number | null;
    /** bloodf Extended: a hand-set exhaust speed holds in every mode (lock), and one is held now (override) */ exhaust_lock?: boolean; exhaust_override?: boolean };
  fan?: number | null; aux_fan?: number | null; chamber?: number | null; mainboard_temp?: number | null; drivers?: Driver[];
  feed?: { state?: string; detected?: boolean }[]; busy?: boolean; machine_state?: string; bindings?: Record<string, number>;
  light?: boolean | null; speed_factor?: number; power_loss?: boolean; reprint?: unknown; exceptions?: unknown[];
  firmware?: Firmware; ace?: Ace | null;
  /** bloodf Extended Firmware (Wave 7): its cameras ('internal', 'usb'), the one shown, controls, remote screen mode */
  cameras?: string[]; camera?: string; camera_controls?: boolean; screen_view_only?: boolean;
  /** bloodf Wave 7: discovery (its features list gates every part below) and the live parts the status follows */
  capabilities?: { features?: string[] } | null; wave7?: Wave7 | null;
  /** filament -> toolhead the next print follows (extruder_map_table); [0, 1, 2, 3, …] is the U1's own. */
  extruder_map?: number[] | null;
  /** Tool change times of this printer (Settings > Printing > Experimental > Tower diagnostics); absent while that is off. */
  swap_times?: SwapTimes;
  read_only?: string;   // why commands are off: Snapmaker Cloud through Snapmaker Orca (else "")
  lan_only?: string;    // why the camera and touchscreen are off: Snapmaker Cloud (they need the U1's own web server)
}
export interface SwapTimes { count: number; median: number | null; mean: number | null; tower_count: number; tower_median: number | null;
  tower_mean: number | null; updated: number | null; needed: number }
/** The strip test the plugin stored on the U1 (striptest.build). */
export interface StripTest { filename: string; mode: string; minutes: number; bed: number; length: number; height: number;
  strips: { n: number; tool: number; treat: string; measured: boolean; x: number; y: number; idle: number | null }[] }
/** multiACE (u1.ace_view): null without it. heads: which unit and slot feeds each toolhead. */
export interface Ace { mode: string; swapping: boolean; heads: Record<string, [number, number] | null>;
  units: { index: number; name: string; connected: boolean; temp: number | null; humidity: number | null; dryer: boolean;
    drying: { temp: number | null; left: number | null } | null; slots: { material: string; status: string; brand: string; colour: string | null }[] }[] }
/** fork: paxx12 | bloodf ('' on the official firmware); brand: 'ForgeU1' on the bloodf fork ('' otherwise);
 *  source_url: the firmware's project page, when it says. */
export interface Firmware { kind: string; version?: string; fork?: string; brand?: string; source_url?: string; active_layer?: string }
export interface Info { lan_only?: string; capabilities?: { features?: string[] } | null; address: string; firmware: Firmware; printer: string; generation: number;
  cameras?: string[]; camera?: string; camera_controls?: boolean; screen_view_only?: boolean;
  limits?: { hotend: number; bed: number } }
export interface Spool { id: number; name: string; vendor: string; material: string; colour?: string; colours?: string[];
  remaining?: number | null; initial?: number | null; location?: string; filament_id?: number; low?: boolean; use_first?: boolean;
  /** pressure_advance_matrix: {"0.4_standard": 0.032} */ pa?: Record<string, number> }
export interface StockView {
  spooler: { state: string; text: string; detail?: string; version?: string; links?: number };
  /** code 'own': U1 Control's own Spoolman list, as Spooler shares none (origin 'printer' when read through the U1). */
  stock: { state: string; code?: string; text: string; detail?: string; rows: Spool[]; key: string; ts?: number; origin?: string; source?: string };
  same_spoolman: boolean | null; usage: string; bindings: Record<string, number>;
}
export interface UsageEntry { id: string; at: number | null; spool?: number | null; grams?: number; head?: number; file?: string;
  error?: string; printer?: string; printer_name?: string; acknowledged_at?: number; spool_name?: string;
  /** Recordable in Spoolman from the page (usage_book): no Spoolman call was made for it ("restart" / "unseen"). */
  can_book?: boolean;
  /** For the Spoolman and the printer the page shows: its spool list and toolhead links apply. */
  same_spoolman?: boolean; same_printer?: boolean;
  /** Recorded in Spoolman from the page at this time (acknowledged entries). */
  booked_at?: number }
export interface UsageView { pending: { file: string; printer: string }[]; unconfirmed: UsageEntry[]; acknowledged: UsageEntry[];
  acknowledged_total: number; save_error: string; restore_notice: string }
export interface Automation { key: string; label: string; help: string; automagic: unknown; choices: string[] | null }
export interface Config { settings: Record<string, any>; automations: Automation[]; mode: string; stored: Record<string, unknown>;
  spooler: { installed?: boolean; url?: string; dismissed?: boolean }; version: string;
  /** Whether the selected U1 process preset runs "U1 print setup"; null when no U1 is selected. */
  pipeline?: { preset: string; on: boolean } | null;
  /** OrcaSlicer can bring the U1 Control tab forward (show_page): Settings offers show_tab_after_print. */
  can_show_page?: boolean;
  /** Set at registration. Missing if the host cannot read persistent settings at startup. */
  external_setup_active?: boolean | null }
/** What the plugin needs and can't install (requirements.py): ok, missing, or unknown (not known yet / can't be read). */
export interface Requirement { id: 'printer_agents' | 'extended_firmware' | 'spoolman' | 'spooler'; status: 'ok' | 'missing' | 'unknown';
  details: { version?: string; url?: string; via?: string } }
/** A toolhead's OrcaSlicer preset as Apply to project filaments picks it (preset_matches): reasons are filmatch [code, value]. */
export interface PresetMatch { head: number; name: string; source: 'linked' | 'remembered' | 'spooler' | 'auto' | 'none'; score: number | null;
  reasons: unknown; confident: boolean; candidates: { name: string; score: number; reasons: unknown; shown?: string }[]; remembered_key: string;
  /** The name the card shows (a Spooler preset as Spooler/<preset>); name is what is picked and applied. */ shown?: string }
/** bloodf Extended Firmware Wave 7, as the status carries it (wave7_ops._w7_view): each null where the printer lacks it. */
export interface Schedule { scheduled: boolean; state: string; filename: string; start_at: number | null; remaining_s: number | null;
  preheat_lead_s: number | null; preheat_bed_temp: number | null; preheat_chamber_temp: number | null; preheat_started: boolean; error: string }
export interface NightMode { active: boolean; in_schedule_window: boolean; schedule_enabled: boolean; dim_backlight: boolean; backlight_available: boolean;
  start_time: string; end_time: string; backlight_pct: number | null; manual_override: boolean | null; error: string }
export interface Soak { active?: boolean; stage?: string; target_temp?: number; current_temp?: number; hold_remaining_s?: number; elapsed_s?: number }
export interface PauseAt { enabled?: boolean; target_layer?: number; current_layer?: number; total_layer?: number }
export interface HealthAlert { code: string; severity: string; message: string }
export interface Wave7 { schedule?: Schedule | null; night_mode?: NightMode | null; chamber_soak?: Soak | null; pause_at_layer?: PauseAt | null;
  quiet_mode?: { enabled?: boolean } | null; health_alerts?: HealthAlert[] }
