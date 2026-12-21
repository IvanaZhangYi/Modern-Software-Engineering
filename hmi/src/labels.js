export const AGENT_LABEL = {
  coordinator: '协商中心',
  arbiter: '仲裁器',
  environment: '环境调节',
  safety: '安全预警',
  passenger: '乘客需求',
  driver_monitor: '驾驶员监测',
  recorder: '数据记录',
  simulator: '仿真器',
  edge: '边缘推理',
  assistant: '智能助手',
  hmi: '中控屏',
}

export const FATIGUE_GRADE = ['正常', '轻度疲劳', '中度疲劳', '重度疲劳']

export const SCENARIO_LABEL = {
  negotiation: '联合协商',
  neg_rest: '休息调光',
  neg_air: '换气协商',
  neg_retry: '动态重协商',
  neg_conflict: '灯光强冲突',
  baseline: '常态',
  fatigue: '疲劳驾驶',
  cold_conflict: '冲突仲裁',
  air_quality: '空气质量',
  collision: '碰撞预警',
  distracted_collision: '分心+碰撞',
  demo: '完整演示',
}

export const DRIVER_LABEL = {
  normal: '状态正常',
  distracted: '注意力分散',
  tired: '疲劳',
  asleep: '闭眼 / 瞌睡',
}

export const PRIORITY_LABEL = {
  safety: '安全',
  driver_state: '驾驶员状态',
  passenger_explicit: '乘客指令',
  comfort_auto: '舒适调节',
}

export const SETTING_LABEL = {
  'hvac.set_temp': '主驾温度',
  'hvac.set_temp_passenger': '副驾温度',
  'hvac.fan': '风量',
  'hvac.air_mode': '循环模式',
  'seat_heater.level': '座椅加热',
  'cabin_light.brightness': '车内灯光',
  'seatbelt.pretension': '安全带预紧',
  'media.playlist': '音乐',
  'media.volume': '媒体音量',
}

export const EMOTION_LABEL = {
  anger: '生气', contempt: '不耐烦', disgust: '烦躁', fear: '紧张',
  happiness: '开心', neutral: '平静', sadness: '低落', surprise: '惊讶',
}

export const PLAYLIST_LABEL = { off: '关闭', light: '轻音乐', energetic: '动感音乐' }

export function formatSetting(key, value) {
  if (value === undefined || value === null) return '—'
  switch (key) {
    case 'hvac.set_temp':
    case 'hvac.set_temp_passenger': return `${Number(value).toFixed(1)}℃`
    case 'hvac.fan': return `${value} 档`
    case 'hvac.air_mode': return value === 'fresh' ? '外循环' : '内循环'
    case 'seat_heater.level': return value ? `${value} 档` : '关'
    case 'cabin_light.brightness': return `${value}%`
    case 'seatbelt.pretension': return value ? '已预紧' : '正常'
    case 'media.playlist': return PLAYLIST_LABEL[value] || value
    case 'media.volume': return `${value}`
    default: return String(value)
  }
}
