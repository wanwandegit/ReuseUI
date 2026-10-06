# Index of the 92 Components by Category

This index serves both human browsing and system integration. The `candidate ID` is the stable identifier; the `ArkTS class` is the name used to invoke the component.
Components within the same category retain their own upstream visual differences; grouping them does not mean they were re-merged.

## Category Overview

| Category | Count |
|---|---:|
| Navigation and menus | 10 |
| Basic controls and forms | 15 |
| Cards, lists, and data display | 23 |
| Search, refresh, and status feedback | 8 |
| Messaging, community, and social | 5 |
| Images and image editing | 8 |
| Audio, video, and media | 5 |
| Dialogs and pickers | 5 |
| Maps, campus, and routes | 2 |
| Health and tasks | 2 |
| Shopping and products | 2 |
| Special visuals and interactions | 1 |
| Other standalone components | 6 |

## Component Details

### Navigation and Menus (10)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `community_bottom_tabs` | TabContentView | `VvCommunityBottomTabs` | codelab-multi-community-application | — | 1 |
| `community_hot_title` | HotTitleView | `VvCommunityHotTitle` | codelab-multi-community-application | — | 1 |
| `news_tab_bar` | TabBar | `VvNewsTabBar` | codelab-news-data | `HcContentTabsAdapter` | 1 |
| `pie_breadcrumb` | PieBreadcrumb | `VvPieBreadcrumb` | pie-design | `HcBreadcrumbVariantAdapter` | 1 |
| `pie_hamburger_menu` | PieHamburgerMenu | `VvPieHamburgerMenu` | pie-design | `HcMenuVariantAdapter` | 1 |
| `ranking_title` | TitleComponent | `VvRankingTitle` | codelab-ranking | — | 1 |
| `scan_title` | ScanTitle | `VvScanTitle` | harmony-scan-kit | — | 1 |
| `swiper_top_bar` | TopBar | `VvSwiperTopBar` | codelab-swiper | `HcContentTabsAdapter` | 1 |
| `video_icon_view` | IconView | `VvVideoShortcutStrip` | codelab-multi-video-application | — | 1 |
| `water_classify` | ClassifyComponent | `VvWaterClassify` | codelab-water-flow | — | 1 |

### Basic Controls and Forms (15)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `cart_product_item_stepper` | ProductItemView | `VvCartProductItem` | codelab-shopping-cart-v2 | `HcCartItemAdapter` | 1 |
| `dialog_birth_date_picker` | BirthDatePickerDialogPattern | `VvBirthDatePickerDialog` | codelab-multiple-dialog | `HcChoiceDialogAdapter` | 1 |
| `dialog_gender_choice` | GenderChoiceDialogPattern | `VvGenderChoiceDialog` | codelab-multiple-dialog | `HcChoiceDialogAdapter` | 1 |
| `health_target_time_picker` | targetSettingDialogBuilder | `VvHealthTargetTimePicker` | codelab-healthy-life | — | 1 |
| `health_task_template_picker` | AddTaskComponent | `VvHealthTaskTemplatePicker` | codelab-healthy-life | — | 1 |
| `image_bipolar_slider` | SliderComponent | `VvBipolarSlider` | codelab-image-edit | — | 1 |
| `login_form_panel` | LoginBottom | `VvLoginFormPanel` | codelab-login | `HcLoginPanelVariantAdapter` | 1 |
| `login_mine_item` | Item | `VvMineSettingItem` | codelab-login | `HcSettingsItemVariantAdapter` | 1 |
| `pedometer_input_dialog` | InputDialog | `VvStepGoalDialog` | codelab-pedometer | — | 1 |
| `pie_icon_button` | PieIconButton | `VvPieIconButton` | pie-design | `HcPieIconButtonAdapter` | 1 |
| `scan_custom_button` | CustomButton | `VvScanCapsuleButton` | harmony-scan-kit | `HcScanButtonAdapter` | 1 |
| `scan_custom_label` | CustomLabel | `VvScanLabel` | harmony-scan-kit | — | 1 |
| `share_form_item` | FormItem | `VvShareFormItem` | harmony-share-kit | — | 1 |

### Cards, Lists, and Data Display (23)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `campus_build_list_item` | BuildListItem | `VvCampusBuildingInfo` | codelab-ox-horn-campus | — | 1 |
| `campus_swiper_list_item` | SwiperListItem | `VvCampusSwiperCard` | codelab-ox-horn-campus | — | 1 |
| `campus_trains` | Trains | `VvCampusTransitRoutes` | codelab-ox-horn-campus | `HcCampusPanelAdapter` | 1 |
| `campus_zones` | Zones | `VvCampusZoneCarousel` | codelab-ox-horn-campus | `HcCampusPanelAdapter` | 1 |
| `communication_conversation_item` | ConversationItem | `VvConversationItem` | codelab-multi-device-communication | `HcConversationRowAdapter` | 1 |
| `community_hot_list_item` | HotListItemView | `VvCommunityHotListItem` | codelab-multi-community-application | `HcHotRankingAdapter` | 1 |
| `files_public_tab` | publicFilesTab | `VvPublicFilesPanel` | codelab-files-manager | — | 1 |
| `health_achievement_grid` | AchievementComponent | `VvAchievementGrid` | codelab-healthy-life | — | 1 |
| `health_task_list` | TaskListComponent | `VvHealthTaskList` | codelab-healthy-life | — | 1 |
| `linkage_course_item` | CourseItem | `VvLinkageCourseItem` | codelab-second-level-linkage | `HcCourseCardAdapter` | 1 |
| `login_mine_title` | MineTitleView | `VvMineProfileHeader` | codelab-login | `HcProfileHeaderVariantAdapter` | 1 |
| `music_playlist` | PlayList | `VvMusicPlayList` | codelab-music-home | — | 1 |
| `news_item` | NewsItem | `VvNewsCard` | codelab-news-data | `HcNewsCardVariantAdapter` | 1 |
| `pedometer_completion_status` | CompletionStatus | `VvPedometerCompletion` | codelab-pedometer | — | 1 |
| `pedometer_current_situation` | CurrentSituation | `VvPedometerCurrentSituation` | codelab-pedometer | — | 1 |
| `pie_image_card` | PieImageCard | `VvPieImageCard` | pie-design | `HcPieImageCardAdapter` | 3 |
| `ranking_list_header` | ListHeaderComponent | `VvRankingHeader` | codelab-ranking | — | 1 |
| `ranking_list_item` | ListItemComponent | `VvRankingItem` | codelab-ranking | `HcRankingItemAdapter` | 1 |
| `share_knock_guide_card` | KnockShareGuideCard | `VvKnockShareGuideCard` | harmony-share-kit | `HcShareGuideAdapter` | 1 |
| `share_more_record_editor` | SharedRecord (MoreRecord.ets) | `VvDynamicRecordList` | harmony-share-kit | — | 1 |
| `video_recommended_video` | RecommendedVideo | `VvRecommendedVideoGrid` | codelab-multi-video-application | — | 1 |
| `water_flow_item` | FlowItemComponent | `VvWaterFlowItem` | codelab-water-flow | `HcWaterProductAdapter` | 1 |

### Search, Refresh, and Status Feedback (8)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `community_search_bar` | SearchBarView | `VvCommunitySearchBar` | codelab-multi-community-application | `HcSearchVariantAdapter` | 1 |
| `news_load_more_layout` | LoadMoreLayout | `VvNewsLoadMore` | codelab-news-data | `HcNewsStateAdapter` | 1 |
| `news_refresh_load_layout` | CustomLayout | `VvNewsRefreshLoadState` | codelab-news-data | `HcNewsStateAdapter` | 1 |
| `scan_code_layout` | CodeLayout | `VvScanCodeOverlay` | harmony-scan-kit | `HcScanOverlayAdapter` | 1 |
| `scan_line` | ScanLine | `VvScanLineIndicator` | harmony-scan-kit | — | 1 |
| `scan_loading` | ScanLoading | `VvScanLoading` | harmony-scan-kit | — | 1 |
| `scan_mask_layer` | MaskLayer | `VvScanMaskLayer` | harmony-scan-kit | — | 1 |
| `water_search` | SearchComponent | `VvWaterSearch` | codelab-water-flow | `HcSearchVariantAdapter` | 1 |

### Messaging, Community, and Social (5)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `communication_detail_bottom` | ConversationDetailBottom | `VvConversationComposer` | codelab-multi-device-communication | — | 1 |
| `community_micro_blog` | MicroBlogView | `VvCommunityMicroBlog` | codelab-multi-community-application | — | 1 |
| `pie_chat_message_bubble` | PieChatMessageBubble | `VvPieChatBubble` | pie-design | `HcPieMessageAdapter` | 2 |
| `swiper_comment_actions` | CommentView | `VvShortVideoActionRail` | codelab-swiper | — | 1 |

### Images and Image Editing (8)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `campus_image_animation` | ImageAnimation | `VvCampusImageStack` | codelab-ox-horn-campus | — | 1 |
| `campus_image_dialog` | ImageView | `VvCampusImageDialog` | codelab-ox-horn-campus | — | 1 |
| `image_adjustment_tabs` | AdjustContentView | `VvImageAdjustmentTabs` | codelab-image-edit | — | 1 |
| `image_crop_ratio_selector` | CropRatioSelectorPattern | `VvCropRatioSelector` | codelab-image-edit | `HcImageEditControlsAdapter` | 1 |
| `image_rotation_controls` | ImageRotationControlsPattern | `VvImageRotationControls` | codelab-image-edit | `HcImageEditControlsAdapter` | 1 |
| `picture_thumbnail` | ThumbnailView | `VvPictureThumbnail` | sample-picture-preview | — | 1 |
| `picture_zoom_image` | ImageItemView | `VvZoomableImage` | sample-picture-preview | `HcImageViewerVariantAdapter` | 1 |
| `swiper_picture_sort` | PictureSort | `VvPictureSort` | codelab-swiper | `HcMediaGridAdapter` | 1 |

### Audio, Video, and Media (5)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `music_album_component` | AlbumComponent | `VvMusicAlbumHeader` | codelab-music-home | — | 1 |
| `music_control_area_component` | ControlAreaComponent | `VvMusicControlArea` | codelab-music-home | `HcMediaControlsVariantAdapter` | 1 |
| `music_mini_player` | Player | `VvMusicMiniPlayer` | codelab-music-home | `HcMiniPlayerVariantAdapter` | 1 |
| `swiper_banner` | Banner | `VvMediaBanner` | codelab-swiper | — | 1 |
| `swiper_description` | DescriptionView | `VvSwiperDescription` | codelab-swiper | — | 1 |

### Dialogs and Pickers (5)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `canvas_prize_dialog` | PrizeDialog | `VvPrizeDialogContent` | codelab-canvas-component | — | 1 |
| `dialog_hobby_multi_select` | HobbyMultiSelectDialog | `VvHobbyMultiSelectDialog` | codelab-multiple-dialog | `HcChoiceDialogAdapter` | 1 |
| `dialog_save_confirm` | SaveConfirmDialogPattern | `VvSaveConfirmDialog` | codelab-multiple-dialog | `HcChoiceDialogAdapter` | 1 |
| `health_task_check_in` | taskClockDialogBuilder | `VvHealthCheckInDialog` | codelab-healthy-life | `HcHealthTaskVariantAdapter` | 1 |
| `scan_picker_dialog` | PickerDialog | `VvScanPickerDialog` | harmony-scan-kit | — | 1 |

### Maps, Campus, and Routes (2)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `campus_map_panel` | CustomPanel | `VvCampusMapPanel` | codelab-ox-horn-campus | `HcCampusPanelAdapter` | 1 |

### Health and Tasks (2)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `health_task_editor` | EditTaskComponent | `VvHealthTaskEditor` | codelab-healthy-life | `HcHealthTaskVariantAdapter` | 1 |
| `health_week_calendar` | WeekCalendarComponent | `VvWeekCalendar` | codelab-healthy-life | — | 1 |

### Shopping and Products (2)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `cart_checkout_statistics` | StatisticsView | `VvCartCheckout` | codelab-shopping-cart-v2 | — | 1 |
| `water_flow_grid` | WaterFlowComponent | `VvMasonryGrid` | codelab-water-flow | — | 1 |

### Special Visuals and Interactions (1)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `canvas_lottery_wheel` | LotteryWheelCanvas | `VvLotteryWheel` | codelab-canvas-component | — | 1 |

### Other Standalone Components (6)

| Candidate ID | Original component | ArkTS class | Source | Adapter layer | Screenshots |
|---|---|---|---|---|---:|
| `files_application_tab` | ApplicationFileTab | `VvApplicationFileTab` | codelab-files-manager | — | 1 |
| `linkage_classify_item` | ClassifyItem | `VvLinkageClassifyItem` | codelab-second-level-linkage | — | 1 |
| `login_title` | LoginTitle | `VvLoginBrandHeader` | codelab-login | — | 1 |
| `scan_bottom` | ScanBottom | `VvScanBottomBar` | harmony-scan-kit | — | 1 |
| `swiper_movie_sort` | MovieSort | `VvMovieSort` | codelab-swiper | `HcMediaGridAdapter` | 1 |
| `water_swiper` | SwiperComponent | `VvWaterSwiper` | codelab-water-flow | — | 1 |
