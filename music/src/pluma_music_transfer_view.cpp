/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_transfer_view.h"

#include "core/file_utilities.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "mainwidget.h"
#include "pluma_music/pluma_music_cover.h"
#include "pluma_music/pluma_music_line.h"
#include "pluma_music/pluma_music_rows.h"
#include "pluma_music/pluma_music_section.h"
#include "pluma_music/pluma_music_session.h"
#include "pluma_music/pluma_music_transfers.h"
#include "ui/widgets/fields/input_field.h"
#include "ui/widgets/buttons.h"
#include "ui/widgets/labels.h"
#include "ui/widgets/popup_menu.h"
#include "ui/abstract_button.h"
#include "ui/painter.h"
#include "window/window_session_controller.h"
#include "styles/style_menu_icons.h"
#include "styles/style_pluma_music.h"

namespace PlumaMusic {
namespace {

constexpr auto kLinkLimit = 2048;

[[nodiscard]] QString ServiceTitle(const QString &service) {
	return (service == u"youtube"_q)
		? tr::lng_pluma_music_transfer_youtube_music(tr::now)
		: (service == u"spotify"_q)
		? tr::lng_pluma_music_transfer_spotify(tr::now)
		: QString();
}

[[nodiscard]] QString TransferTitle(const Transfer &transfer) {
	return transfer.playlist
		? transfer.playlist->title
		: transfer.favorites
		? tr::lng_pluma_music_liked(tr::now)
		: transfer.title;
}

[[nodiscard]] QString TransferText(const Transfer &transfer) {
	auto result = tr::lng_pluma_music_transfer_moved(tr::now)
		+ u": %1 / %2"_q.arg(transfer.moved).arg(
			std::max(transfer.listed, transfer.total));
	if (transfer.missing > 0) {
		result += u" \u00B7 "_q
			+ tr::lng_pluma_music_transfer_missing(tr::now)
			+ u": %1"_q.arg(transfer.missing);
	}
	return result;
}

// One list: its cover, how many of its tracks are here and how far it is.
class TransferRow final : public Ui::AbstractButton {
public:
	TransferRow(
		QWidget *parent,
		not_null<Window::SessionController*> controller,
		Transfer transfer)
	: AbstractButton(parent)
	, _controller(controller)
	, _transfers(&controller->session().plumaMusic().transfers())
	, _transfer(std::move(transfer))
	, _covers(&controller->session(), [=] { update(); }) {
		setAcceptBoth(true);
		setName();
		addClickHandler([=](Qt::MouseButton button) {
			if (button == Qt::RightButton) {
				showMenu();
			} else {
				open();
			}
		});
	}

	void apply(const Transfer &transfer) {
		_transfer = transfer;
		setName();
		update();
	}

protected:
	int resizeGetHeight(int newWidth) override {
		return st::plumaMusicRowHeight;
	}
	void onStateChanged(State was, StateChangeSource source) override {
		update();
	}
	void paintEvent(QPaintEvent *e) override {
		auto p = QPainter(this);
		if (isOver() || isDown()) {
			p.fillRect(e->rect(), st::windowBgOver);
		}
		const auto padding = ContentPadding(width());
		const auto size = st::plumaMusicRowCover;
		const auto cover = _transfer.playlist
			? MakeCover(*_transfer.playlist)
			: LikedCover();
		_covers.paint(
			p,
			cover,
			QRect(padding, (height() - size) / 2, size, size),
			st::plumaMusicRowCoverRadius);
		const auto left = padding + size + st::plumaMusicNoticeSkip;
		const auto available = width() - padding - left;
		const auto &title = st::plumaMusicRowTitleFont;
		const auto &about = st::plumaMusicRowSubtitleFont;
		const auto line = _transfer.done
			? 0
			: (2 * st::plumaMusicTransferProgress);
		auto top = (height() - title->height - about->height - line) / 2;
		p.setFont(title);
		p.setPen(st::windowFg);
		p.drawText(
			left,
			top + title->ascent,
			title->elided(TransferTitle(_transfer), available));
		top += title->height;
		p.setFont(about);
		p.setPen(st::windowSubTextFg);
		p.drawText(
			left,
			top + about->ascent,
			about->elided(TransferText(_transfer), available));
		top += about->height + st::plumaMusicTransferProgress;
		if (!_transfer.done) {
			const auto total = std::max(_transfer.total, 1);
			PaintLine(
				p,
				QRectF(
					left,
					top,
					available,
					st::plumaMusicTransferProgress),
				std::min(
					(_transfer.moved + _transfer.missing) / float64(total),
					1.),
				st::windowActiveTextFg->c,
				st::windowBgRipple->c);
		}
	}

private:
	void setName() {
		setAccessibleName(
			TransferTitle(_transfer) + u", "_q + TransferText(_transfer));
	}
	void open() {
		if (_transfer.playlist) {
			Open(_controller, PlaylistPage{ *_transfer.playlist });
		} else if (_transfer.favorites) {
			Open(_controller, LibraryListPage{ Filter::Tracks });
		}
	}
	void showMenu() {
		_menu = base::make_unique_q<Ui::PopupMenu>(
			this,
			st::popupMenuWithIcons);
		_menu->addAction(tr::lng_pluma_music_transfer_open(tr::now), [=] {
			open();
		}, &st::plumaMusicMenuPlaylist);
		const auto id = _transfer.id;
		if (_transfer.missing > 0) {
			_menu->addAction(
				tr::lng_pluma_music_transfer_missing(tr::now),
				[=] { Open(_controller, TransferMissingPage{ id }); },
				&st::plumaMusicSuggestionIcon);
		}
		_menu->addAction(_transfer.done
			? tr::lng_pluma_music_transfer_forget(tr::now)
			: tr::lng_pluma_music_transfer_stop(tr::now), [=] {
			_transfers->remove(id, _controller->uiShow());
		}, &st::menuIconCancel);
		_menu->popup(QCursor::pos());
	}

	const not_null<Window::SessionController*> _controller;
	const not_null<Transfers*> _transfers;
	Transfer _transfer;
	Covers _covers;
	base::unique_qptr<Ui::PopupMenu> _menu;

};

void AddNote(
		not_null<Ui::VerticalLayout*> container,
		const QString &text) {
	container->add(
		object_ptr<Ui::FlatLabel>(
			container,
			text,
			st::plumaMusicTransferNote),
		st::plumaMusicTransferNotePadding);
}

} // namespace

TransfersView::TransfersView(
	QWidget *parent,
	not_null<Window::SessionController*> controller)
: VerticalLayout(parent)
, _controller(controller)
, _transfers(&controller->session().plumaMusic().transfers())
, _services(add(object_ptr<Ui::VerticalLayout>(this)))
, _ways(add(object_ptr<Ui::VerticalLayout>(this)))
, _list(add(object_ptr<Ui::VerticalLayout>(this))) {
	setupLink();
	_transfers->changes() | rpl::on_next([=] {
		// Not from inside of a button that goes away with it.
		crl::on_main(this, [=] { refresh(); });
	}, lifetime());
	_transfers->watch(lifetime());
	refresh();
}

TransfersView::~TransfersView() = default;

void TransfersView::setupLink() {
	AddNote(_ways, tr::lng_pluma_music_transfer_text(tr::now));
	const auto field = _ways->add(
		object_ptr<Ui::InputField>(
			_ways,
			st::plumaMusicTransferField,
			tr::lng_pluma_music_transfer_link()),
		st::plumaMusicTransferFieldPadding);
	field->setMaxLength(kLinkLimit);
	const auto send = _ways->add(
		object_ptr<Ui::RoundButton>(
			_ways,
			tr::lng_pluma_music_transfer_start(),
			st::plumaMusicPlayButton),
		st::plumaMusicTransferButtonPadding,
		style::al_left);
	const auto start = [=] {
		const auto link = field->getLastText().trimmed();
		if (link.isEmpty()) {
			field->showError();
			return;
		}
		_transfers->start(link, _controller->uiShow(), crl::guard(field, [=] {
			field->clear();
		}));
	};
	field->submits() | rpl::on_next(start, field->lifetime());
	send->setClickedCallback(start);
	_updates.events_starting_with({}) | rpl::on_next([=] {
		send->setDisabled(_transfers->state().sending);
	}, send->lifetime());

	const auto file = AddIconRow(
		_ways,
		tr::lng_pluma_music_transfer_file(),
		st::plumaMusicPickFiles);
	file->setClickedCallback([=] {
		FileDialog::GetOpenPath(
			_controller->content().get(),
			tr::lng_pluma_music_transfer_file(tr::now),
			FileDialog::AllFilesFilter(),
			crl::guard(this, [=](FileDialog::OpenResult &&result) {
				if (!result.paths.isEmpty()) {
					_transfers->startFile(
						result.paths.front(),
						_controller->uiShow());
				}
			}));
	});
	AddNote(_ways, tr::lng_pluma_music_transfer_file_text(tr::now));
}

void TransfersView::refresh() {
	refreshServices();
	refreshList();
	_updates.fire({});
	resizeToWidth(width());
}

void TransfersView::refreshServices() {
	const auto &state = _transfers->state();
	auto shown = QStringList();
	for (const auto &service : state.services) {
		if (!ServiceTitle(service).isEmpty()) {
			shown.push_back(service);
		}
	}
	const auto key = shown.join(QChar('|'))
		+ QChar('#')
		+ state.signingIn
		+ (state.reading ? u"+"_q : QString());
	if (_shownServices == key) {
		return;
	}
	_shownServices = key;
	_services->clear();
	if (shown.empty()) {
		return;
	}
	for (const auto &service : shown) {
		// While the person is at the page of the service it is the way back.
		const auto waited = (state.signingIn == service) && !state.reading;
		const auto row = AddIconRow(
			_services,
			rpl::single(waited
				? (ServiceTitle(service)
					+ u" \u00B7 "_q
					+ tr::lng_cancel(tr::now))
				: ServiceTitle(service)),
			st::plumaMusicLibraryTransfer);
		row->setDisabled(!state.signingIn.isEmpty() && !waited);
		row->setClickedCallback([=] {
			if (waited) {
				_transfers->cancelSignIn();
			} else {
				_transfers->signIn(service, _controller->uiShow());
			}
		});
	}
	AddNote(_services, state.reading
		? tr::lng_pluma_music_transfer_sign_in_reading(tr::now)
		: tr::lng_pluma_music_transfer_sign_in_text(tr::now));
}

void TransfersView::refreshList() {
	const auto &list = _transfers->state().list;
	const auto ids = list
		| ranges::views::transform(&Transfer::id)
		| ranges::to_vector;
	const auto running = ranges::any_of(list, [](const Transfer &transfer) {
		return !transfer.done;
	});
	if (_shownList == ids && _shownRunning == running) {
		return;
	}
	_shownList = ids;
	_shownRunning = running;
	_list->clear();
	if (list.empty()) {
		return;
	}
	AddShelfTitle(_list, tr::lng_pluma_music_transfers());
	for (const auto &transfer : list) {
		const auto id = transfer.id;
		const auto row = _list->add(
			object_ptr<TransferRow>(_list, _controller, transfer));
		_updates.events() | rpl::on_next([=] {
			const auto &list = _transfers->state().list;
			const auto i = ranges::find(list, id, &Transfer::id);
			if (i != end(list)) {
				row->apply(*i);
			}
		}, row->lifetime());
	}
	if (ranges::any_of(list, [](const Transfer &transfer) {
		return transfer.listed > transfer.total;
	})) {
		AddNote(_list, tr::lng_pluma_music_transfer_partial(tr::now));
	}
	if (running) {
		AddNote(_list, tr::lng_pluma_music_transfers_text(tr::now));
	}
}

} // namespace PlumaMusic
