/**
 * MovieApp 自定义组件库 - MovieCard
 * 电影/节目内容卡片，含海报、渐变遮罩、标题、元信息
 * 从 Search Result Page / Favourite Screen 设计稿提取
 */

export interface MovieCardOptions {
  /** 海报图片资源 */
  poster: ResourceStr;
  /** 标题 */
  title: string;
  /** 分类标签，如 "Horror"、"Action" */
  genre?: string;
  /** 评分 */
  rating?: string;
  /** 时长 */
  duration?: string;
  /** 年龄限制，如 "18+" */
  ageRating?: string;
  /** 卡片宽度，默认 262 */
  width?: number;
  /** 卡片高度，默认 175 */
  height?: number;
  /** 是否显示推荐标记 */
  showBadge?: boolean;
  /** 点击回调 */
  onClick?: () => void;
}

@Builder
export function MovieCard(options: MovieCardOptions) {
  Stack({ alignContent: Alignment.BottomStart }) {
    // 海报图片
    Image(options.poster)
      .width(options.width ?? 262)
      .height(options.height ?? 175)
      .objectFit(ImageFit.Cover)
      .borderRadius(12)

    // 渐变遮罩（底部深色）
    Column()
      .width('100%')
      .height('60%')
      .linearGradient({
        angle: 180,
        colors: [['#00000000', 0.0], ['#CC000000', 1.0]]
      })
      .borderRadius({ bottomLeft: 12, bottomRight: 12 })

    // 内容信息
    Column() {
      Text(options.title)
        .fontSize(14)
        .fontWeight(FontWeight.Bold)
        .fontColor('#FFFFFF')
        .maxLines(1)
        .textOverflow({ overflow: TextOverflow.Ellipsis })

      Row() {
        if (options.rating) {
          Text('★ ' + options.rating)
            .fontSize(11)
            .fontColor('#FFC774')
        }
        if (options.duration) {
          Text(options.duration)
            .fontSize(11)
            .fontColor('#CCFFFFFF')
            .margin({ left: 8 })
        }
        if (options.genre) {
          Text(options.genre)
            .fontSize(11)
            .fontColor('#CCFFFFFF')
            .margin({ left: 8 })
        }
      }
      .margin({ top: 4 })
    }
    .width('100%')
    .padding({ left: 12, right: 12, bottom: 12 })
  }
  .width(options.width ?? 262)
  .height(options.height ?? 175)
  .onClick(options.onClick)
}