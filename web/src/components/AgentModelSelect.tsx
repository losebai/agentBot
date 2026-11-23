import { Alert } from 'antd';
import { ModelSelect } from './ModelSelect';
import { useModelDirectory } from './useModelDirectory';

/** 各路由只允许已启用模型，图片生成还须模型显式声明生图能力。 */
export function AgentModelSelect({ token, value, onChange, visionValue, imageValue, audioValue, fallbackValue,
  onVisionChange, onImageChange, onAudioChange, onFallbackChange }: {
  token: string; value: number; onChange: (value: number) => void;
  visionValue?: number | null; imageValue?: number | null; audioValue?: number | null; fallbackValue?: number | null;
  onVisionChange?: (value: number | null) => void;
  onImageChange?: (value: number | null) => void;
  onAudioChange?: (value: number | null) => void;
  onFallbackChange?: (value: number | null) => void;
}) {
  const { page, busy, error, load } = useModelDirectory(token);

  const disabledIds = new Set(page.items.filter(model => !model.enabled).map(model => model.id));
  const selectedRoutes = [
    { label: onVisionChange ? '聊天模型' : '默认模型', id: value },
    ...(onVisionChange ? [{ label: '图片理解模型', id: visionValue }] : []),
    ...(onImageChange ? [{ label: '图片生成模型', id: imageValue }] : []),
    ...(onAudioChange ? [{ label: '语音生成模型', id: audioValue }] : []),
    ...(onFallbackChange ? [{ label: '错误转发模型', id: fallbackValue }] : []),
  ];

  return <>
    {error && <Alert type="error" showIcon message={'模型列表读取失败：' + error} />}
    <fieldset><legend>模型路由</legend>
    {selectedRoutes.filter(route => route.id && disabledIds.has(route.id)).map(route =>
      <p key={route.label} className="field-help">{route.label}已停用，请重新选择已启用的模型。</p>)}
    {onVisionChange && onFallbackChange && <p className="field-help">聊天、图片理解、图片生成、语音生成和错误转发模型可以复用；专用媒体模型须开启对应能力。</p>}
    <label>{onVisionChange ? '聊天模型' : '默认模型'}<ModelSelect ariaLabel={onVisionChange ? '聊天模型' : '默认模型'} numeric required
      models={page.items} value={value} loading={busy} onOpen={() => void load()} onChange={next => onChange(Number(next))} /></label>
    {onVisionChange && <label>图片理解模型<ModelSelect ariaLabel="图片理解模型" numeric nullable vision
      models={page.items} value={visionValue ?? null} loading={busy} onOpen={() => void load()}
      placeholder="未配置：带图请求将报错" onChange={next => onVisionChange(next === null ? null : Number(next))} /></label>}
    {onVisionChange && <p className="field-help">带图请求必须配置图片理解模型，留空会报错。无法选择的模型尚未启用图片理解。请先在“供应商与模型”的模型列表中开启“图片理解”，开关会立即保存，重新打开模型选择框即可获取最新状态。</p>}
    {onImageChange && <label>图片生成模型<ModelSelect ariaLabel="图片生成模型" numeric nullable image
      models={page.items} value={imageValue ?? null} loading={busy} onOpen={() => void load()}
      placeholder="未配置：模型直接生图将报错" onChange={next => onImageChange(next === null ? null : Number(next))} /></label>}
    {onImageChange && <p className="field-help">请先在“供应商与模型”中为生图模型开启图片生成协议。此绑定仅供“模型直接生图”工具使用，留空不会使用聊天模型。</p>}
    {onAudioChange && <label>语音生成模型<ModelSelect ariaLabel="语音生成模型" numeric nullable audio
      models={page.items} value={audioValue ?? null} loading={busy} onOpen={() => void load()}
      placeholder="未配置：语音生成将报错" onChange={next => onAudioChange(next === null ? null : Number(next))} /></label>}
    {onAudioChange && <p className="field-help">在“供应商与模型”中开启语音生成能力，再授权“模型语音生成”工具。支持 OpenAI 和 MOSS；调用时明确指定音色，MOSS 使用音色 ID。</p>}
    {onFallbackChange && <label>错误转发模型<ModelSelect ariaLabel="错误转发模型" numeric nullable
      models={page.items} value={fallbackValue ?? null} loading={busy} onOpen={() => void load()}
      placeholder="不启用错误转发" onChange={next => onFallbackChange(next === null ? null : Number(next))} /></label>}
    {onFallbackChange && <p className="field-help">模型失败时由备用模型接管一次，继续使用已有工具结果。与本次使用的模型相同时不会重复请求同一模型。带图请求的备用模型也需启用图片理解。</p>}
    </fieldset>
  </>;
}
