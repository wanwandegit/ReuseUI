/**
 * MovieApp 自定义组件库 - ProfileHeader
 * 用户头像/信息头部组件
 * 从 Actress Screen / Profile Screen 设计稿提取
 */

export interface ProfileHeaderOptions {
  /** 头像图片资源 */
  avatar?: ResourceStr;
  /** 用户名称 */
  name: string;
  /** 用户账号/简介 */
  subtitle?: string;
  /** 头像尺寸，默认 80 */
  avatarSize?: number;
  /** 统计信息列表，如 [("Watched", "12"), ("Series", "5"), ("Want", "8")] */
  stats?: Array<{ label: string; value: string }>;
}

@Builder
export function ProfileHeader(options: ProfileHeaderOptions) {
  Column() {
    // 头像
    if (options.avatar) {
      Image(options.avatar)
        .width(options.avatarSize ?? 80)
        .height(options.avatarSize ?? 80)
        .borderRadius((options.avatarSize ?? 80) / 2)
        .objectFit(ImageFit.Cover)
    } else {
      Circle()
        .width(options.avatarSize ?? 80)
        .height(options.avatarSize ?? 80)
        .fill('#F5F6F7')
    }

    // 名称
    Text(options.name)
      .fontSize(20)
      .fontWeight(FontWeight.Bold)
      .fontColor('#333333')
      .margin({ top: 12 })

    // 副标题
    if (options.subtitle) {
      Text(options.subtitle)
        .fontSize(13)
        .fontColor('#999999')
        .margin({ top: 4 })
    }

    // 统计信息
    if (options.stats) {
      Row() {
        ForEach(options.stats, (stat: { label: string; value: string }) => {
          Column() {
            Text(stat.value)
              .fontSize(18)
              .fontWeight(FontWeight.Bold)
              .fontColor('#333333')
            Text(stat.label)
              .fontSize(11)
              .fontColor('#999999')
              .margin({ top: 2 })
          }
          .layoutWeight(1)
          .alignItems(HorizontalAlign.Center)
        }, (stat: { label: string }) => stat.label)
      }
      .width('100%')
      .padding({ top: 16, left: 40, right: 40 })
    }
  }
  .width('100%')
  .alignItems(HorizontalAlign.Center)
}