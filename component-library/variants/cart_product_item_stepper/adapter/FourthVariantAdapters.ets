import { VvBipolarSlider, VvCartCheckout, VvCartProductItem,
  VvCommunitySearchBar, VvConversationComposer, VvConversationItem, VvPrizeDialogContent,
  VvRankingTitle, VvWaterClassify, VvWaterSearch, VvWeekCalendar } from './FourthVisualVariants'

@Component export struct HcConversationRowAdapter { @Prop image: ResourceStr = ''; @Prop title: ResourceStr = '';
  @Prop subtitle: ResourceStr = ''; @Prop trailing: ResourceStr = ''; onClick: () => void = () => {};
  build() { VvConversationItem({ avatar: this.image, name: this.title, message: this.subtitle, time: this.trailing, onPress: this.onClick }) } }
@Component export struct HcSearchVariantAdapter { @Prop variant: string = 'community'; @Prop placeholder: ResourceStr = '';
  onSearch: (value: string) => void = () => {}; build() { if (this.variant === 'water') { VvWaterSearch({ text: this.placeholder }) }
  else { VvCommunitySearchBar({ placeholder: this.placeholder, onSearch: this.onSearch }) } } }
@Component export struct HcCartItemAdapter { @Prop image: ResourceStr = ''; @Prop title: ResourceStr = ''; @Prop price: number = 0;
  @Prop count: number = 0; onCountChange: (delta: number) => void = () => {}; build() { VvCartProductItem({ image: this.image,
    name: this.title, price: this.price, count: this.count, onCountChange: this.onCountChange }) } }

export { VvConversationComposer, VvRankingTitle, VvBipolarSlider,
  VvCartCheckout, VvWeekCalendar, VvPrizeDialogContent, VvWaterClassify }
