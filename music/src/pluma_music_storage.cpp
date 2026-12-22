/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_storage.h"

#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "pluma_music/pluma_music_actions.h"
#include "pluma_music/pluma_music_downloads.h"
#include "pluma_music/pluma_music_section.h"
#include "settings/settings_common.h"
#include "ui/boxes/single_choice_box.h"
#include "ui/layers/generic_box.h"
#include "ui/text/format_values.h"
#include "ui/widgets/buttons.h"
#include "ui/wrap/slide_wrap.h"
#include "ui/wrap/vertical_layout.h"
#include "ui/vertical_list.h"
#include "window/window_controller.h"
#include "window/window_session_controller.h"
#include "styles/style_settings.h"

namespace PlumaMusic {
namespace {

constexpr auto kGigabyte = int64(1024) * 1024 * 1024;
constexpr int64 kLimits[] = {
	0,
	1 * kGigabyte,
	5 * kGigabyte,
	10 * kGigabyte,
	50 * kGigabyte,
};

[[nodiscard]] QString LimitText(int64 limit) {
	return limit
		? (QString::number(limit / kGigabyte)
			+ ' '
			+ tr::lng_size_gigabytes(tr::now))
		: tr::lng_pluma_music_no_limit(tr::now);
}

} // namespace

void FillStorage(
		not_null<Ui::VerticalLayout*> container,
		not_null<Window::SessionController*> controller) {
	const auto downloads = &controller->session().plumaMusic().downloads();
	const auto changed = [=] {
		return rpl::single(rpl::empty) | rpl::then(downloads->changes());
	};
	Ui::AddSubsectionTitle(container, tr::lng_pluma_music_downloaded_music());
	Settings::AddButtonWithLabel(
		container,
		tr::lng_pluma_music_downloaded(),
		changed() | rpl::map([=] {
			return Ui::FormatSizeText(downloads->size());
		}) | rpl::distinct_until_changed(),
		st::settingsButtonNoIcon
	)->setClickedCallback([=] {
		controller->window().hideSettingsAndLayer();
		Open(controller, DownloadsPage());
	});
	Settings::AddButtonWithLabel(
		container,
		tr::lng_pluma_music_downloads_limit(),
		changed() | rpl::map([=] {
			return LimitText(downloads->limit());
		}) | rpl::distinct_until_changed(),
		st::settingsButtonNoIcon
	)->setClickedCallback([=] {
		controller->show(Box([=](not_null<Ui::GenericBox*> box) {
			auto options = std::vector<QString>();
			auto selected = 0;
			for (const auto limit : kLimits) {
				if (limit == downloads->limit()) {
					selected = int(options.size());
				}
				options.push_back(LimitText(limit));
			}
			SingleChoiceBox(box, {
				.title = tr::lng_pluma_music_downloads_limit(),
				.options = options,
				.initialSelection = selected,
				.callback = [=](int index) {
					downloads->setLimit(kLimits[index]);
				},
			});
		}));
	});
	const auto remove = container->add(
		object_ptr<Ui::SlideWrap<Ui::SettingsButton>>(
			container,
			object_ptr<Ui::SettingsButton>(
				container,
				tr::lng_pluma_music_remove_all_downloads(),
				st::settingsAttentionButton)));
	remove->entity()->setClickedCallback([=] {
		ShowRemoveDownloads(controller);
	});
	remove->toggleOn(changed() | rpl::map([=] {
		return (downloads->size() > 0) || !downloads->unfinished().empty();
	}));
	remove->finishAnimating();
}

} // namespace PlumaMusic
