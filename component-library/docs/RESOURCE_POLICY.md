# Component Image Resource Policy and Provenance

This library copies only upstream resources that directly improve component visuals and whose provenance is traceable. Resources fall into two categories:

- `fixed`: part of the component structure, such as icons, player buttons, and expand arrows, provided with a default value inside the component.
- `demo`: business content such as avatars, covers, product images, and campus photos, passed in only by the `Index.ets` example; the host project should replace them when reusing the component.

As a result, release components never hardcode example product images, avatars, or page screenshots as business defaults.

## Included Resources

| Library resource | Type | Used by | Upstream repository | Upstream path |
|---|---|---|---|---|
| `vv_music_album.png` | `fixed` | VvMusicAlbumHeader / VvMusicMiniPlayer | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_album.png` |
| `vv_music_previous.svg` | `fixed` | VvMusicControlArea | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_public_forward.svg` |
| `vv_music_play.svg` | `fixed` | VvMusicControlArea | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_public_play.svg` |
| `vv_music_pause.svg` | `fixed` | VvMusicControlArea | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_public_pause.svg` |
| `vv_music_next.svg` | `fixed` | VvMusicControlArea | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_public_next.svg` |
| `vv_playlist_play_all.svg` | `fixed` | VvMusicPlayList | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_play_all.svg` |
| `vv_playlist_order.svg` | `fixed` | VvMusicPlayList | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_order_play.svg` |
| `vv_playlist_sort.svg` | `fixed` | VvMusicPlayList | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_sort_list.svg` |
| `vv_playlist_more.svg` | `fixed` | VvMusicPlayList | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_list_more.svg` |
| `vv_player_play.svg` | `fixed` | VvMusicMiniPlayer | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_play.svg` |
| `vv_player_pause.svg` | `fixed` | VvMusicMiniPlayer | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_pause.svg` |
| `vv_player_next.svg` | `fixed` | VvMusicMiniPlayer | `codelab-music-home` | `features/musiclist/src/main/resources/base/media/ic_next.svg` |
| `vv_message_emoji.svg` | `fixed` | VvConversationComposer | `codelab-multi-device-communication` | `features/home/src/main/resources/base/media/ic_public_emoji.svg` |
| `vv_message_add.svg` | `fixed` | VvConversationComposer | `codelab-multi-device-communication` | `features/home/src/main/resources/base/media/ic_public_add_norm.svg` |
| `vv_search.svg` | `fixed` | VvCommunitySearchBar | `codelab-multi-community-application` | `features/hot/src/main/resources/base/media/ic_public_input_search.svg` |
| `vv_voice.svg` | `fixed` | VvCommunitySearchBar | `codelab-multi-community-application` | `features/hot/src/main/resources/base/media/ic_public_voice.svg` |
| `vv_rank_back.svg` | `fixed` | VvRankingTitle | `codelab-ranking` | `entry/src/main/resources/base/media/ic_public_back.svg` |
| `vv_rank_refresh.png` | `fixed` | VvRankingTitle / news loading states | `codelab-ranking` | `entry/src/main/resources/base/media/loading.png` |
| `vv_water_search.png` | `fixed` | VvWaterSearch | `codelab-water-flow` | `entry/src/main/resources/base/media/ic_search.png` |
| `vv_water_more.png` | `fixed` | VvWaterClassify | `codelab-water-flow` | `entry/src/main/resources/base/media/ic_more.png` |
| `vv_water_split.png` | `fixed` | VvWaterClassify | `codelab-water-flow` | `entry/src/main/resources/base/media/ic_split_line.png` |
| `vv_campus_panel_down.png` | `fixed` | VvCampusMapPanel / VvCampusSwiperCard | `codelab-ox-horn-campus` | `entry/src/main/resources/base/media/ic_panel_down.png` |
| `vv_campus_panel_up.png` | `fixed` | VvCampusMapPanel | `codelab-ox-horn-campus` | `entry/src/main/resources/base/media/ic_panel_up.png` |
| `vv_campus_train_map.png` | `fixed` | VvCampusTransitRoutes | `codelab-ox-horn-campus` | `entry/src/main/resources/base/media/ic_train_map.png` |
| `vv_rotate_left.png` | `fixed` | VvImageRotationControls | `codelab-image-edit` | `entry/src/main/resources/base/media/ic_anti_clockwise.png` |
| `vv_rotate_right.png` | `fixed` | VvImageRotationControls | `codelab-image-edit` | `entry/src/main/resources/base/media/ic_clockwise.png` |
| `vv_rotate_reset.png` | `fixed` | VvImageRotationControls | `codelab-image-edit` | `entry/src/main/resources/base/media/ic_reset.png` |
| `vv_lottery_background.png` | `fixed` | VvLotteryWheel | `codelab-canvas-component` | `entry/src/main/resources/base/media/ic_background.png` |
| `vv_lottery_center.png` | `fixed` | VvLotteryWheel / prize demo | `codelab-canvas-component` | `entry/src/main/resources/base/media/ic_center.png` |
| `vv_demo_avatar.png` | `demo` | avatar examples | `codelab-swiper` | `entry/src/main/resources/base/media/head.png` |
| `vv_demo_banner_1.png` | `demo` | image card / banner | `codelab-swiper` | `entry/src/main/resources/base/media/image1.png` |
| `vv_demo_banner_2.png` | `demo` | image card / banner | `codelab-swiper` | `entry/src/main/resources/base/media/image2.png` |
| `vv_demo_banner_3.png` | `demo` | image card / banner | `codelab-swiper` | `entry/src/main/resources/base/media/image3.png` |
| `vv_demo_photo_1.png` | `demo` | picture list | `codelab-swiper` | `entry/src/main/resources/base/media/photo1.png` |
| `vv_demo_photo_2.png` | `demo` | picture list | `codelab-swiper` | `entry/src/main/resources/base/media/photo2.png` |
| `vv_demo_movie_1.png` | `demo` | movie list | `codelab-swiper` | `entry/src/main/resources/base/media/movie1.png` |
| `vv_demo_movie_2.png` | `demo` | movie list | `codelab-swiper` | `entry/src/main/resources/base/media/movie2.png` |
| `vv_demo_movie_3.png` | `demo` | movie list | `codelab-swiper` | `entry/src/main/resources/base/media/movie3.png` |
| `vv_demo_product_1.png` | `demo` | product / water-flow | `codelab-shopping-cart-v2` | `entry/src/main/resources/base/media/1.png` |
| `vv_demo_product_2.png` | `demo` | product / water-flow | `codelab-shopping-cart-v2` | `entry/src/main/resources/base/media/2.png` |
| `vv_demo_product_3.png` | `demo` | product / water-flow | `codelab-shopping-cart-v2` | `entry/src/main/resources/base/media/3.png` |
| `vv_demo_course.png` | `demo` | course / hot topic | `codelab-second-level-linkage` | `entry/src/main/resources/base/media/ic_img_1.png` |
| `vv_demo_news.png` | `demo` | news card | `codelab-news-data` | `entry/src/main/resources/base/media/news.png` |
| `vv_demo_login.png` | `demo` | login brand | `codelab-login` | `entry/src/main/resources/base/media/icon.png` |
| `vv_demo_profile.png` | `demo` | profile | `codelab-login` | `entry/src/main/resources/base/media/ic_account.png` |
| `vv_demo_files.png` | `demo` | file panel | `codelab-files-manager` | `entry/src/main/resources/base/media/img.png` |
| `vv_demo_folder.png` | `demo` | file panel | `codelab-files-manager` | `entry/src/main/resources/base/media/ic_folder_add2.png` |
| `vv_demo_zoom.png` | `demo` | thumbnail / zoom | `sample-picture-preview` | `entry/src/main/resources/base/media/ic_image1.png` |
| `vv_demo_campus_1.jpg` | `demo` | campus cards | `codelab-ox-horn-campus` | `entry/src/main/resources/base/media/ic_A_1.jpg` |
| `vv_demo_campus_2.jpg` | `demo` | campus cards | `codelab-ox-horn-campus` | `entry/src/main/resources/base/media/ic_A_2.jpg` |
| `vv_demo_campus_3.jpg` | `demo` | campus cards | `codelab-ox-horn-campus` | `entry/src/main/resources/base/media/ic_A_3.jpg` |

| `vv_lottery_cake.png` | `demo` | VvPrizeDialogContent | `codelab-canvas-component` | `entry/src/main/resources/base/media/ic_cake.png` |

## Reuse Conventions

Business image parameters still use `ResourceStr` / `ResourceStr[]`. For example:

```ts
VvCartProductItem({
  image: $r('app.media.product_cover'),
  name: 'Product',
  price: 99
  onCountChange: (delta: number) => {}
})
```

See `docs/resource_manifest.json` for the complete machine-readable list.
