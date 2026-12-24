/*
This file is part of Pluma, built on Telegram Desktop.

For license and copyright information please follow this link:
https://github.com/telegramdesktop/tdesktop/blob/master/LEGAL
*/
#include "pluma_music/pluma_music_actions.h"

#include "core/file_utilities.h"
#include "lang/lang_keys.h"
#include "main/main_session.h"
#include "mainwidget.h"
#include "pluma_music/pluma_music_downloads.h"
#include "pluma_music/pluma_music_player.h"
#include "pluma_music/pluma_music_rows.h"
#include "pluma_music/pluma_music_section.h"
#include "pluma_music/pluma_music_share.h"
#include "ui/boxes/confirm_box.h"
#include "ui/effects/radial_animation.h"
#include "ui/image/image_prepare.h"
#include "ui/layers/generic_box.h"
#include "ui/widgets/fields/input_field.h"
#include "ui/widgets/menu/menu_add_action_callback.h"
#include "ui/widgets/buttons.h"
#include "ui/widgets/labels.h"
#include "ui/toast/toast.h"
#include "ui/wrap/vertical_layout.h"
#include "window/window_session_controller.h"
#include "styles/style_layers.h"
#include "styles/style_menu_icons.h"
#include "styles/style_pluma_music.h"

#include <QtCore/QBuffer>

namespace PlumaMusic {
namespace {

// The limits of the server (pkg/musiclibrary).
constexpr auto kTitleLimit = 128;
constexpr auto kAboutLimit = 255;
constexpr auto kPlaylistsPage = 100;
constexpr auto kCoverSide = 1000;
constexpr auto kCoverQuality = 90;
constexpr auto kGoDuration = crl::time(3000);

// The middle of a picture as a square, as every cover is shown.
[[nodiscard]] QByteArray PrepareCover(
		const QString &path,
		const QByteArray &content) {
	auto image = Images::Read({
		.path = content.isEmpty() ? path : QString(),
		.content = content,
		.forceOpaque = true,
	}).image;
	const auto side = std::min(image.width(), image.height());
	if (side <= 0) {
		return {};
	}
	image = image.copy(
		(image.width() - side) / 2,
		(image.height() - side) / 2,
		side,
		side);
	if (side > kCoverSide) {
		image = image.scaled(
			kCoverSide,
			kCoverSide,
			Qt::IgnoreAspectRatio,
			Qt::SmoothTransformation);
	}
	auto result = QByteArray();
	auto buffer = QBuffer(&result);
	image.save(&buffer, "JPG", kCoverQuality);
	return result;
}

[[nodiscard]] Fn<void(Error)> ToastError(
		not_null<Window::SessionController*> controller) {
	return crl::guard(controller, [=](Error error) {
		controller->showToast(ActionErrorText(error));
	});
}

template <typename Item>
void Toggle(
		not_null<Window::SessionController*> controller,
		Music::Kind kind,
		const Item &item) {
	auto &music = controller->session().plumaMusic();
	const auto save = !music.saved(kind, item.id);
	if constexpr (std::is_same_v<Item, Playlist>) {
		music.setSaved(item, save, ToastError(controller));
	} else {
		music.setSaved(kind, item.id, save, ToastError(controller));
	}
	if constexpr (std::is_same_v<Item, Track>) {
		if (save) {
			ShowDone(
				controller,
				tr::lng_pluma_music_added_to_liked(tr::now),
				LibraryListPage{ Filter::Tracks });
		} else {
			controller->showToast(
				tr::lng_pluma_music_removed_from_liked(tr::now));
		}
	} else {
		controller->showToast(save
			? tr::lng_pluma_music_added_to_library(tr::now)
			: tr::lng_pluma_music_removed_from_library(tr::now));
	}
}

void PlaylistBox(
		not_null<Ui::GenericBox*> box,
		rpl::producer<QString> title,
		rpl::producer<QString> submitText,
		const QString &name,
		const QString &about,
		Fn<void(QString name, QString about, Fn<void()> fail)> submit) {
	box->setTitle(std::move(title));
	const auto &padding = st::plumaMusicBoxFieldPadding;
	const auto nameField = box->addRow(
		object_ptr<Ui::InputField>(
			box,
			st::defaultInputField,
			tr::lng_pluma_music_playlist_name(),
			name),
		padding);
	nameField->setMaxLength(kTitleLimit);
	const auto aboutField = box->addRow(
		object_ptr<Ui::InputField>(
			box,
			st::defaultInputField,
			tr::lng_pluma_music_playlist_about(),
			about),
		padding);
	aboutField->setMaxLength(kAboutLimit);
	box->setFocusCallback([=] {
		nameField->setFocusFast();
	});

	const auto sending = box->lifetime().make_state<bool>(false);
	const auto send = [=] {
		const auto name = nameField->getLastText().trimmed();
		if (name.isEmpty()) {
			nameField->showError();
			return;
		} else if (*sending) {
			return;
		}
		*sending = true;
		submit(name, aboutField->getLastText().trimmed(), crl::guard(box, [=] {
			*sending = false;
		}));
	};
	nameField->submits() | rpl::on_next([=] {
		aboutField->setFocus();
	}, nameField->lifetime());
	aboutField->submits() | rpl::on_next([=] {
		send();
	}, aboutField->lifetime());
	box->addButton(std::move(submitText), send);
	box->addButton(tr::lng_cancel(), [=] { box->closeBox(); });
}

} // namespace

void ShowDone(
		not_null<Window::SessionController*> controller,
		const QString &text,
		PageId page) {
	auto config = Ui::Toast::Config{
		.text = tr::marked(text + u"  "_q).append(
			tr::link(tr::semibold(tr::lng_pluma_music_go(tr::now)))),
		.filter = crl::guard(controller, [=](
				const ClickHandlerPtr &,
				Qt::MouseButton button) {
			if (button == Qt::LeftButton) {
				controller->hideLayer();
				Open(controller, page);
			}
			return false;
		}),
		.duration = kGoDuration,
	};
	controller->showToast(std::move(config));
}

void ToggleSaved(
		not_null<Window::SessionController*> controller,
		const Track &track) {
	Toggle(controller, Music::Kind::Track, track);
}

void ToggleSaved(
		not_null<Window::SessionController*> controller,
		const Album &album) {
	Toggle(controller, Music::Kind::Album, album);
}

void ToggleSaved(
		not_null<Window::SessionController*> controller,
		const Artist &artist) {
	Toggle(controller, Music::Kind::Artist, artist);
}

void ToggleSaved(
		not_null<Window::SessionController*> controller,
		const Playlist &playlist) {
	Toggle(controller, Music::Kind::Playlist, playlist);
}

void AddTrackActions(
		not_null<Window::SessionController*> controller,
		const Track &track,
		const Ui::Menu::MenuCallback &add,
		TrackPlace place) {
	auto &music = controller->session().plumaMusic();
	const auto player = &music.player();
	if (!player->gone(track)) {
		add(tr::lng_pluma_music_play_next(tr::now), crl::guard(player, [=] {
			const auto started = !player->current();
			player->playNext(track);
			if (!started) {
				controller->showToast(tr::lng_pluma_music_plays_next(tr::now));
			}
		}), &st::plumaMusicMenuPlay);
		add(tr::lng_pluma_music_add_to_queue(tr::now), crl::guard(player, [=] {
			const auto started = !player->current();
			player->append(track);
			if (!started) {
				controller->showToast(
					tr::lng_pluma_music_added_to_queue(tr::now));
			}
		}), &st::plumaMusicMenuQueue);
		add(tr::lng_pluma_music_start_radio(tr::now), crl::guard(player, [=] {
			player->startRadio(track.id, track);
		}), &st::menuIconStartStream);
	}
	if (place == TrackPlace::Section) {
		add(tr::lng_context_forward_msg(tr::now), [=] {
			ShowShare(controller->uiShow(), track);
		}, &st::plumaMusicMenuForward);
	}
	add(tr::lng_pluma_music_add_to_playlist(tr::now), [=] {
		ShowAddToPlaylist(controller, { track.id });
	}, &st::plumaMusicMenuPlaylist);
	{
		using Status = DownloadState::Status;
		const auto status = music.downloads().state(track.id).status;
		if (status == Status::Done) {
			add(tr::lng_pluma_music_remove_download(tr::now), [=] {
				ToggleDownloaded(controller, track);
			}, &st::plumaMusicMenuDownloaded);
		} else if (!player->gone(track)) {
			const auto start = (status == Status::None)
				|| (status == Status::Failed);
			add(start
				? tr::lng_pluma_music_download(tr::now)
				: tr::lng_context_cancel_download(tr::now), [=] {
				ToggleDownloaded(controller, track);
			}, start ? &st::plumaMusicMenuDownload : &st::menuIconCancel);
		}
	}
	const auto saved = music.saved(Music::Kind::Track, track.id);
	add(saved
		? tr::lng_pluma_music_remove_from_library(tr::now)
		: tr::lng_pluma_music_add_to_library(tr::now), [=] {
		ToggleSaved(controller, track);
	}, saved ? &st::plumaMusicMenuHeartSaved : &st::plumaMusicMenuHeart);
	if (track.albumId) {
		add(tr::lng_pluma_music_open_album(tr::now), [=] {
			Open(controller, AlbumPage{ track.albumId });
		}, &st::plumaMusicMenuAlbum);
	}
	if (track.artistId) {
		add(tr::lng_pluma_music_open_artist(tr::now), [=] {
			Open(controller, ArtistPage{ track.artistId });
		}, &st::plumaMusicMenuArtist);
	}
}

void ToggleDownloaded(
		not_null<Window::SessionController*> controller,
		const Track &track) {
	using Status = DownloadState::Status;
	auto &downloads = controller->session().plumaMusic().downloads();
	const auto status = downloads.state(track.id).status;
	if (status == Status::None || status == Status::Failed) {
		downloads.add({ track });
		controller->showToast(tr::lng_pluma_music_downloading(tr::now));
	} else {
		downloads.remove(track.id);
		if (status == Status::Done) {
			controller->showToast(
				tr::lng_pluma_music_download_removed(tr::now));
		}
	}
}

void PlayAlbum(
		not_null<Window::SessionController*> controller,
		AlbumId id) {
	const auto music = &controller->session().plumaMusic();
	music->requestAlbum(id, [=](AlbumFull full) {
		music->player().playAll(std::move(full.tracks), false);
	}, crl::guard(controller, [=](Error error) {
		controller->showToast(LoadErrorText(error));
	}));
}

void ShowCreatePlaylist(
		not_null<Window::SessionController*> controller,
		std::vector<TrackId> tracks,
		bool open) {
	const auto music = &controller->session().plumaMusic();
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		PlaylistBox(
			box,
			tr::lng_pluma_music_new_playlist(),
			tr::lng_create_group_create(),
			QString(),
			QString(),
			[=](QString name, QString about, Fn<void()> fail) {
				const auto weak = base::make_weak(box);
				music->createPlaylist(name, about, tracks, crl::guard(
					controller,
					[=](Playlist playlist) {
						if (const auto strong = weak.get()) {
							strong->closeBox();
						}
						if (!tracks.empty() && !open) {
							ShowDone(
								controller,
								tr::lng_pluma_music_added_to_playlist(
									tr::now),
								PlaylistPage{ playlist });
						}
						if (open) {
							Open(controller, PlaylistPage{ playlist });
						}
					}), [=, toast = ToastError(controller)](Error error) {
						toast(error);
						fail();
					});
			});
	}));
}

void ShowEditPlaylist(
		not_null<Window::SessionController*> controller,
		const Playlist &playlist) {
	const auto music = &controller->session().plumaMusic();
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		PlaylistBox(
			box,
			tr::lng_pluma_music_edit_playlist(),
			tr::lng_settings_save(),
			playlist.title,
			playlist.about,
			[=](QString name, QString about, Fn<void()> fail) {
				const auto weak = base::make_weak(box);
				const auto close = [=] {
					if (const auto strong = weak.get()) {
						strong->closeBox();
					}
				};
				auto edit = Music::PlaylistEdit();
				if (name != playlist.title) {
					edit.title = name;
				}
				if (about != playlist.about) {
					edit.about = about;
				}
				if (!edit.title && !edit.about) {
					close();
					return;
				}
				music->editPlaylist(playlist, edit, [=](Playlist) {
					close();
				}, [=, toast = ToastError(controller)](Error error) {
					toast(error);
					fail();
				});
			});
	}));
}

void ChoosePlaylistCover(
		not_null<Window::SessionController*> controller,
		const Playlist &playlist) {
	const auto weak = base::make_weak(controller);
	const auto chosen = [=](FileDialog::OpenResult &&result) {
		if (result.paths.isEmpty() && result.remoteContent.isEmpty()) {
			return;
		}
		const auto path = result.paths.isEmpty()
			? QString()
			: result.paths.front();
		crl::async([=, content = result.remoteContent] {
			auto picture = PrepareCover(path, content);
			crl::on_main(weak, [=, picture = std::move(picture)] {
				const auto controller = weak.get();
				if (picture.isEmpty()) {
					controller->showToast(tr::lng_bad_photo(tr::now));
					return;
				}
				controller->session().plumaMusic().setPlaylistCover(
					playlist,
					picture,
					crl::guard(controller, [=](Playlist) {
						controller->showToast(
							tr::lng_pluma_music_cover_changed(tr::now));
					}),
					ToastError(controller));
			});
		});
	};
	FileDialog::GetOpenPath(
		controller->content().get(),
		tr::lng_pluma_music_choose_cover(tr::now),
		FileDialog::ImagesFilter(),
		chosen);
}

void DropPlaylistCover(
		not_null<Window::SessionController*> controller,
		const Playlist &playlist) {
	controller->session().plumaMusic().setPlaylistCover(
		playlist,
		QByteArray(),
		crl::guard(controller, [=](Playlist) {
			controller->showToast(
				tr::lng_pluma_music_cover_changed(tr::now));
		}),
		ToastError(controller));
}

void ShowDeletePlaylist(
		not_null<Window::SessionController*> controller,
		const Playlist &playlist,
		Fn<void()> done) {
	const auto music = &controller->session().plumaMusic();
	controller->show(Ui::MakeConfirmBox({
		.text = tr::lng_pluma_music_delete_playlist_text(),
		.confirmed = [=](Fn<void()> close) {
			music->deletePlaylist(playlist, done, ToastError(controller));
			close();
		},
		.confirmText = tr::lng_box_delete(),
		.confirmStyle = &st::attentionBoxButton,
		.title = tr::lng_pluma_music_delete_playlist(),
	}));
}

void ShowClearHistory(not_null<Window::SessionController*> controller) {
	const auto music = &controller->session().plumaMusic();
	controller->show(Ui::MakeConfirmBox({
		.text = tr::lng_pluma_music_clear_history_text(),
		.confirmed = [=](Fn<void()> close) {
			music->clearHistory([] {}, ToastError(controller));
			close();
		},
		.confirmText = tr::lng_box_delete(),
		.confirmStyle = &st::attentionBoxButton,
		.title = tr::lng_pluma_music_clear_history(),
	}));
}

void ShowRemoveDownloads(not_null<Window::SessionController*> controller) {
	const auto music = &controller->session().plumaMusic();
	controller->show(Ui::MakeConfirmBox({
		.text = tr::lng_pluma_music_remove_all_downloads_text(),
		.confirmed = [=](Fn<void()> close) {
			music->downloads().removeAll();
			close();
		},
		.confirmText = tr::lng_box_delete(),
		.confirmStyle = &st::attentionBoxButton,
		.title = tr::lng_pluma_music_remove_all_downloads(),
	}));
}

void ShowAddToPlaylist(
		not_null<Window::SessionController*> controller,
		std::vector<TrackId> tracks) {
	const auto music = &controller->session().plumaMusic();
	controller->show(Box([=](not_null<Ui::GenericBox*> box) {
		box->setTitle(tr::lng_pluma_music_playlists());
		box->addButton(tr::lng_cancel(), [=] { box->closeBox(); });

		const auto content = box->verticalLayout();
		AddIconRow(
			content,
			tr::lng_pluma_music_new_playlist(),
			st::plumaMusicLibraryAdd
		)->setClickedCallback([=] {
			box->closeBox();
			ShowCreatePlaylist(controller, tracks, false);
		});

		const auto list = content->add(
			object_ptr<Ui::VerticalLayout>(content));
		const auto loading = AddLoading(list);
		const auto request = box->lifetime().make_state<
			Fn<void(QString)>>();
		*request = [=](QString offset) {
			music->requestItems(
				Music::LibraryQuery{ Filter::Playlists },
				offset,
				kPlaylistsPage,
				crl::guard(box, [=](Items items) {
					if (offset.isEmpty()) {
						delete loading;
					}
					for (const auto &playlist : items.playlists) {
						if (!playlist.mine) {
							continue;
						}
						AddCoverRow(list, &controller->session(), {
							.cover = MakeCover(playlist),
							.title = playlist.title,
							.subtitle = playlist.about,
						})->setClickedCallback([=] {
							box->closeBox();
							music->editPlaylist(
								playlist,
								{ .add = tracks },
								crl::guard(controller, [=](Playlist now) {
									ShowDone(
										controller,
										tr::lng_pluma_music_added_to_playlist(
											tr::now),
										PlaylistPage{ now });
								}),
								ToastError(controller));
						});
					}
					list->resizeToWidth(content->width());
					if (!items.nextOffset.isEmpty()) {
						(*request)(items.nextOffset);
					}
				}), crl::guard(box, [=](Error error) {
					if (offset.isEmpty()) {
						delete loading;
					}
					AddMessage(list, LoadErrorText(error));
					list->resizeToWidth(content->width());
				}));
		};
		(*request)(QString());
	}));
}

} // namespace PlumaMusic
