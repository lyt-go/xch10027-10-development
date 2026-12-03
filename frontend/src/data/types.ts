/** 海洋监测数据看板、赤潮预警、站点地图等前端组件的类型定义 */
export type DashboardData = {
  system: string
  version: string
  modules: number
  stations: number
  active_stations: number
  total_records: number
  red_tide_active: number
  deployed_equipment: number
  published_assessments: number
  active_voyages: number
  data_chains: Record<string, boolean>
  generated_at: string
}

export type StationMapData = {
  stations: StationMapItem[]
  total: number
}

export type StationMapItem = {
  station_id: number
  station_name: string
  station_code: string
  sea_area: string
  coords: string
  station_type: string
  status: string
  water_quality: number
  nutrient: number
  current: number
  meteo: number
  equipment: number
  plankton: number
  benthos: number
  sediment: number
  red_tide_risk: boolean
  data_completeness: string
}

export type RedTidePanelData = {
  active_count: number
  total_alerts: number
  risk_areas: RedTideArea[]
  overall_risk: string
}

export type RedTideArea = {
  area: string
  species: string
  density: string
  area_km2: string
  days: string
  quality_records: number
  nutrient_records: number
  severity: string
}

export type ChainData = {
  station: string
  quality_records: number
  nutrient_records: number
  red_tide_alerts: number
  risk_level: string
}

export type BioChainData = {
  area: string
  plankton: number
  benthos: number
  sediment: number
  biodiversity: number
  assessment: number
  avg_shannon: number
  health: string
}

export type HealthIndex = {
  station: string
  total_score: number
  grade: string
  breakdown: {
    water_quality: number
    nutrient: number
    biology: number
    pollution: number
  }
  data_records: number
}

export type OutlierData = {
  total_abnormal: number
  total_pending: number
  module_details: Record<string, {
    total: number
    abnormal: number
    pending: number
    anomaly_rate: string
  }>
  system_status: string
}

export type BiodiversityHotspot = {
  area: string
  shannon: number
  simpson: number
  species_count: number
  status: string
  plankton_records: number
  benthos_records: number
  health_score: number
  grade: string
}

export type PollutionRisk = {
  area: string
  pollution_types: string[]
  confirmed: number
  pending: number
  quality_records: number
  nutrient_records: number
  risk_level: string
}

export type EquipmentStatus = {
  total_equipment: number
  deployed: number
  with_calibration: number
  without_calibration: number
  calibration_coverage: string
  by_type: Record<string, number>
  calibration_summary: Record<string, number>
  equipment_list: {
    equipment_id: string
    type: string
    station: string
    status: string
    calibrations: number
    quality_data: number
    nutrient_data: number
    last_calibration?: string
  }[]
}

export type DependencyMap = {
  modules: string[]
  total_modules: number
  dependencies: Record<string, {
    provides_to: string[]
    depends_on: string[]
    role: string
  }>
}

/** 工作台通用行：后端返回的是中文字段的开放记录，跨模块链接以 _link_ 前缀附加。 */
export type EntryRow = Record<string, any> & {
  id: number
  status?: string
  pending?: boolean
  abnormal?: boolean
}

export type PageResult<T = EntryRow> = {
  items: T[]
  total: number
  page?: number
  size?: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type OverviewCard = { label: string; value: number }
export type OverviewModuleRow = {
  name: string
  created: number
  pending: number
  abnormal: number
}
export type OverviewResult = {
  cards: OverviewCard[]
  modules: OverviewModuleRow[]
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  hold: unknown
  actionTargets: Record<string, string>
  metrics: [string, string, string] | string[]
}

/** 复样合批签收：航次收样单视图。 */
export type ReceiptTube = {
  id: number
  sample_code: string
  样品编号?: string
  voyage: string
  role: '主样' | '复样' | string
  main_code: string
  current_parent_code: string
  receipt_status: string
  receipt_no?: string | null
  signed_at?: string | null
  sign_operator?: string | null
  destination: string
  split_operator?: string
  split_history?: Array<{ at: string; operator: string; from_main: string; to_main: string; remark?: string }>
  station?: string
  depth?: string
  remark?: string
}

export type ReceiptGroup = {
  group_key: string
  voyage: string
  main_code: string
  main_tube: ReceiptTube | null
  replicate_tubes: ReceiptTube[]
  tubes: ReceiptTube[]
  tube_count: number
  independent_units: number
  signed_tube_count: number
  group_status: '已交接' | '部分签收' | '待签收' | '分组冲突待澄清' | string
  live_parent_consistent: boolean
  receipt_nos: string[]
  declared_in_batch_id?: number | null
  conflict?: { group_key: string; message: string; issues?: any[] } | null
  destinations: Array<{ sample_code: string; role: string; destination: string }>
}

export type ReceiptResponsibility = {
  id: number
  voyage: string
  batch_id?: number | null
  group_key: string
  main_code: string
  tube_ids: number[]
  tube_codes: string[]
  reason: string
  status: '待处理' | '已处理' | string
  owner: string
  owner_source?: string
  split_operator?: string
  stage?: string
  created_at: string
  updated_at?: string
  resolved_at?: string | null
  resolver?: string | null
  note?: string
}

export type ReceiptSheet = {
  voyage: string
  voyage_record?: EntryRow | null
  generated_at: string
  tubes: ReceiptTube[]
  groups: ReceiptGroup[]
  summary: ReceiptSummary
  responsibilities: ReceiptResponsibility[]
  handover: string
}

export type ReceiptSummary = {
  tube_count: number
  signed_tube_count: number
  pending_tube_count: number
  conflict_tube_count: number
  group_count: number
  independent_receipt_count: number
  accepted_group_count: number
  accepted_independent_count: number
  conflict_group_count: number
  open_responsibility_count: number
}

export type ReceiptApiResponse<T = any> = {
  ok: boolean
  message?: string
  sheet?: ReceiptSheet
  batch?: any
  items?: T[]
  responsibilities?: ReceiptResponsibility[]
  [key: string]: any
}