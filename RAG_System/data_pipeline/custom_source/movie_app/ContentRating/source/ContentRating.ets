/**
 * MovieApp 自定义组件库 - ContentRating
 * 内容评分标签，含星级评分、分类标签、年龄限制
 * 从 Movie Detail Screen / Search Result Page / Actress Screen 设计稿提取
 */

export interface ContentRatingOptions {
  /** 评分，如 "4.5" */
  rating?: string;
  /** 分类标签，如 "Horror"、"Action"、"Drama" */
  genre?: string;
  /** 年龄限制，如 "18+" */
  ageRating?: string;
  /** 时长，如 "1h 44m" */
  duration?: string;
  /** 文字颜色，默认 "#FFFFFF" */
  fontColor?: ResourceColor;
  /** 评分星星颜色，默认 "#FFC774" */
  starColor?: ResourceColor;
}

@Builder
export function ContentRating(options?: ContentRatingOptions) {
  Row() {
    if (options?.rating) {
      Text('★ ' + options.rating)
        .fontSize(12)
        .fontColor(options?.starColor ?? '#FFC774')
    }
    if (options?.duration) {
      Text(options.duration)
        .fontSize(12)
        .fontColor(options?.fontColor ?? '#999999')
        .margin({ left: 8 })
    }
    // 圆点分隔
    if (options?.rating && options?.genre) {
      Circle()
        .width(4)
        .height(4)
        .fill(options?.fontColor ?? '#999999')
        .margin({ left: 8 })
    }
    if (options?.genre) {
      Text(options.genre)
        .fontSize(12)
        .fontColor(options?.fontColor ?? '#999999')
        .margin({ left: 8 })
    }
    if (options?.ageRating) {
      Text(options.ageRating)
        .fontSize(11)
        .fontWeight(FontWeight.Bold)
        .fontColor(options?.fontColor ?? '#FFFFFF')
        .padding({ left: 4, right: 4, top: 2, bottom: 2 })
        .backgroundColor('#CC000000')
        .borderRadius(3)
        .margin({ left: 8 })
    }
  }
  .alignItems(VerticalAlign.Center)
}