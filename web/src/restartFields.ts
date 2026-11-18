/** 区分扫码与机器人连接的生效时间，设置页使用短提示以保持紧凑。 */
export function restartNotice(fields: string[], compact = false): string {
  if (!compact && fields.length === 1 && fields[0] === 'onebot_v11_accounts') {
    return 'QQ 连接配置已保存，重启后端后机器人连接生效；二维码登录可直接继续。';
  }
  const labels = fields.map(field => field === 'onebot_v11_accounts' ? 'QQ 账号连接配置' : field);
  return `${compact ? '需要重启' : '以下设置需要重启'}：${labels.join(', ')}`;
}
